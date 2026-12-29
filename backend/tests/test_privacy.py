"""What a cloud model must never be sent although the conversation's space is public."""

import asyncio
import contextlib
import json
import runpy
import sqlite3
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from fakes import Factory, FakeLLM, answer, call
from fastapi.testclient import TestClient
from test_agents import API, post, provider, set_router, space, wait_run
from test_browser import FakeDriver
from test_compaction import LONG, Writer
from test_kernel import BACKEND

from argos import context_window, turn_record
from argos.config import Settings
from argos.context_window import Room
from argos.main import create_app
from argos.models import UNKNOWN
from argos.runner import _Hooks  # pyright: ignore[reportPrivateUsage]
from argos.runtime import Event, Msg, ToolSpec

SECRET = "비밀 정기검진"


class World:
    """A local and a cloud model, a public and a private space with one task."""

    def __init__(self, app: Any, client: TestClient) -> None:
        self.app, self.client = app, client
        provider(client, "ollama", "qwen3")
        self.cloud = provider(client, "anthropic", "claude-opus-5-5", api_key="k")["id"]
        set_router(client, adapter="rule")
        self.work = space(client, "work")["id"]
        self.diary = space(client, "diary", private=True)["id"]
        self.task(self.diary, SECRET)
        self.local, self.remote = FakeLLM(), FakeLLM()
        app.state.llm_factory = Factory(qwen3=self.local, claude_opus_5_5=self.remote)

    def task(self, space_id: str, title: str) -> str:
        made = self.client.post(f"{API}/tasks", json={"space_id": space_id, "title": title})
        return made.json()["id"]

    def fresh(self) -> None:
        """A new public space, whose conversation nothing private was ever in."""
        self.work = space(self.client, f"work{len(self.client.get(f'{API}/spaces').json())}")["id"]

    def portal(self, *args: Any) -> Any:
        assert self.client.portal is not None
        return self.client.portal.call(*args)

    def private(self, space_id: str, on: bool = True) -> None:
        assert self.client.patch(f"{API}/spaces/{space_id}", json={"private": on}).is_success

    def ask(self, body: str, *turns: Any, cloud: bool = False, **extra: Any) -> dict[str, Any]:
        (self.remote if cloud else self.local).turns = list(turns)
        if cloud:
            extra["provider_id"] = self.cloud
        target = extra.pop("space_id", self.work)
        response = post(self.client, target, body, **extra)
        assert response.status_code == 201, response.text
        return wait_run(self.client, response.json()["run"]["id"])

    def sent(self) -> str:
        """All that ever went to the cloud model."""
        return "\n".join(
            m.content + json.dumps([c.arguments for c in m.tool_calls], ensure_ascii=False)
            for messages in self.remote.calls
            for m in messages
        )

    def results(self, run: dict[str, Any]) -> list[Any]:
        return [s["result_json"] for s in run["steps"] if s["kind"] == "tool_result"]


@pytest.fixture
def world(settings: Settings) -> Iterator[World]:
    app = create_app(settings)
    with TestClient(app) as client:
        yield World(app, client)


# The open page ---------------------------------------------------------------------------


class Pages(FakeDriver):
    """A browser with a history; a page's text and title name its address."""

    def __init__(self) -> None:
        super().__init__()
        self.history: list[str] = []

    async def goto(self, url: str) -> int | None:
        if "down" in url:
            raise RuntimeError(f"Page.goto: net::ERR_FAILED at {url}\nCall log:\n")
        self.history.append(url)
        return 200

    async def back(self) -> None:
        self.history.pop()

    async def current(self) -> tuple[str, str]:
        url = self.history[-1] if self.history else "about:blank"
        return url, f"title of {url}"

    async def snapshot(self) -> str:
        return f"- button [ref=e1]\n- text: page of {(await self.current())[0]}"


@pytest.fixture
def drivers(world: World) -> list[Pages]:
    made: list[Pages] = []
    browser = world.app.state.browser
    (browser.browsers / "chromium_headless_shell-1" / "INSTALLATION_COMPLETE").mkdir(
        parents=True, exist_ok=True
    )

    def make(_path: Path) -> Pages:
        made.append(Pages())
        return made[-1]

    browser.make_driver = make
    return made


LOOKS = [
    call("browser_find", {"words": "page"}),
    call("browser_read", {}),
    call("browser_screenshot", {}),
    call("browser_click", {"ref": "e1"}),
    call("browser_type", {"ref": "e1", "text": "x"}),
    call("browser_back", {}),
]


@pytest.mark.parametrize("where", ["a private space", "a sensitive turn"])
def test_a_cloud_run_never_sees_a_page_a_local_only_turn_opened(
    world: World, drivers: list[Pages], where: str
) -> None:
    opens = call("browser_open", {"url": "https://clinic.example/mine"})
    if where == "a private space":
        world.ask("열어 줘", opens, answer("열었어요"), space_id=world.diary)
    else:
        world.ask("병원 예약 봐줘", opens, answer("열었어요"))
    news = call("browser_open", {"url": "https://news.example/"})
    run = world.ask("뭐가 열려 있어?", *LOOKS, news, *LOOKS[:2], answer("ok"), cloud=True)
    assert run["status"] == "done", run["error_text"]
    results = world.results(run)
    assert all("no page you may see" in r["error"] for r in results[: len(LOOKS)])
    assert "news.example" in results[-1]["page"]
    assert "clinic" not in world.sent() and "clinic" not in json.dumps(run["steps"])
    # A new browser, not the old one with its history and logins; the looks closed nothing.
    assert [d.history for d in drivers] == [
        ["https://clinic.example/mine"],
        ["https://news.example/"],
    ]
    assert drivers[0].done == [("close", None)]


def test_an_answer_about_a_private_page_stays_local(world: World, drivers: list[Pages]) -> None:
    opens = call("browser_open", {"url": "https://clinic.example/mine"})
    world.ask("병원 예약 봐줘", opens, answer("열었어요"))
    news = call("browser_open", {"url": "https://news.example/"})
    world.ask("뉴스 봐줘", news, call("browser_back", {}), answer("clinic 예약은 금요일"))
    world.ask("고마워", answer("네"), cloud=True)
    assert "clinic" not in world.sent()


def test_the_record_for_the_cloud_has_no_query(world: World, drivers: list[Pages]) -> None:
    world.ask(
        "찾아봐",
        call("browser_open", {"url": "https://down.example/find?q=mykeyword&x=1#frag"}),
        answer("안 열려요"),
    )
    world.ask("왜?", answer("네"), cloud=True)
    sent = world.sent()
    assert "it failed" in sent and "down.example/find" in sent
    assert "mykeyword" not in sent and "frag" not in sent


# What a local turn read --------------------------------------------------------------------


def test_an_answer_that_quotes_a_private_space_stays_local(world: World) -> None:
    world.ask("할 일 뭐 있어?", call("list_tasks", {}), answer(f"{SECRET}이 있어요"))
    world.ask("고마워", answer("네"), cloud=True)
    assert SECRET not in world.sent() and "할 일 뭐" not in world.sent()
    # In another conversation, one that read only public spaces is told as before...
    world.task(world.work, "보고서")
    world.fresh()
    mine = call("list_tasks", {"space_id": world.work})
    world.ask("업무 할 일은?", mine, answer("보고서요"))
    world.ask("응", answer("네"), cloud=True)
    assert "보고서요" in world.sent()
    # ...until a space it read is made private.
    other = space(world.client, "other")["id"]
    world.task(other, "나중 비밀")
    mine = call("list_tasks", {"space_id": other})
    world.ask("다른 할 일은?", mine, answer("나중 비밀이요"))
    world.private(other)
    world.ask("그래", answer("네"), cloud=True)
    assert "나중 비밀" not in world.sent()


@pytest.mark.parametrize("tool", ["list_spaces", "recall", "update_task"])
def test_every_tool_that_reads_a_private_space_marks_the_turn(world: World, tool: str) -> None:
    remember = call("remember", {"content": SECRET})
    world.ask("기억해", remember, answer("네"), space_id=world.diary)
    task = world.client.get(f"{API}/tasks", params={"space_id": world.diary}).json()[0]["id"]
    args = {"task_id": task, "status": "done"} if tool == "update_task" else {}
    world.ask("알려줘", call(tool, args), answer(SECRET))
    world.ask("고마워", answer("네"), cloud=True)
    assert SECRET not in world.sent()


def test_what_a_marked_turn_leaves_behind_stays_local(world: World) -> None:
    later = datetime.now(UTC) + timedelta(hours=2)
    world.ask(
        "정리해 줘",
        call("list_tasks", {}),
        call("schedule_follow_up", {"prompt": f"{SECRET} 갔어?", "due_at": later.isoformat()}),
        call("remember", {"content": f"{SECRET}은 금요일"}),
        call("create_draft", {"title": "초안", "content": SECRET}),
        call("ask_decision", {"question": f"{SECRET} 옮길까?", "options": ["네", "아니요"]}),
        answer("했어요"),
    )
    client, portal = world.client, world.client.portal
    assert portal is not None
    # The question asked later, and the answer to it.
    portal.call(world.app.state.follow_ups.tick, later + timedelta(minutes=1))
    [question] = client.get(f"{API}/follow-ups", params={"status": "all"}).json()
    asked = question["asked_message_id"]
    world.ask("그건 됐고", answer("네"), cloud=True, thread_id=asked)
    world.local.turns = [answer("네") for _ in range(4)]
    client.patch(f"{API}/follow-ups/{question['id']}", json={"status": "answered", "answer": "응"})
    # The decision's answer, and reviews of the draft.
    [card] = client.get(f"{API}/approvals", params={"status": "pending"}).json()
    answered = client.post(
        f"{API}/approvals/{card['id']}/resolve", json={"approve": True, "choice": "네"}
    )
    assert answered.is_success, answered.text
    [draft] = client.get(f"{API}/spaces/{world.work}/drafts").json()
    comment = {"revision": 1, "paragraph_index": 0, "body": "짧게"}
    assert client.post(f"{API}/drafts/{draft['id']}/comments", json=comment).status_code == 201
    bot = {"name": "sky", "display_name": "sky", "provider_id": world.cloud}
    made = client.post(f"{API}/bots", json=bot).json()
    handoff = {"bot_id": made["id"], "instruction": "봐줘"}
    refused = client.post(f"{API}/drafts/{draft['id']}/handoff", json=handoff)
    assert refused.status_code == 403, refused.text
    for run in client.get(f"{API}/runs").json():
        wait_run(client, run["id"])
    world.ask("기억나?", call("recall", {}), answer("네"), cloud=True)
    assert SECRET not in world.sent()


def test_a_rule_that_fires_on_a_marked_turn_stays_local(world: World) -> None:
    body = {
        "name": "규칙",
        "space_id": world.work,
        "trigger_kind": "event",
        "event_filter": {"object_type": "message", "actor": "agent:"},
        "prompt_template": "요약해: {summary}",
    }
    bot = world.client.post(f"{API}/bots", json={"name": "sky", "display_name": "sky"}).json()
    world.client.patch(f"{API}/bots/{bot['id']}", json={"provider_id": world.cloud})
    made = world.client.post(f"{API}/automations", json={**body, "bot_id": bot["id"]})
    assert made.status_code == 201, made.text
    portal = world.client.portal
    assert portal is not None
    tick = world.app.state.automations.tick
    portal.call(tick, datetime.now(UTC))
    world.remote.turns = [answer("네")]
    world.ask("할 일 뭐 있어?", call("list_tasks", {}), answer(f"{SECRET}이 있어요"))
    portal.call(tick, datetime.now(UTC))
    [fired] = world.client.get(f"{API}/automations/{made.json()['id']}/runs").json()
    assert (fired["status"], fired["error"]) == ("error", "sensitive_cloud_blocked")
    assert not world.remote.calls


# Made private meanwhile ----------------------------------------------------------------------


class Meddler:
    """Runs `act` while a cloud call is being answered, before the next one is made."""

    def __init__(self, llm: Any, act: Callable[[], None], at: int = 1) -> None:
        self.llm, self.act, self.at, self.count = llm, act, at, 0

    async def stream(self, messages: list[Msg], tools: list[ToolSpec]) -> AsyncIterator[Event]:
        self.count += 1
        if self.count == self.at:
            await asyncio.to_thread(self.act)
        async for event in self.llm.stream(messages, tools):
            yield event


def test_a_space_made_private_during_a_run_ends_it(world: World) -> None:
    other = space(world.client, "other")["id"]
    world.task(other, "나중 비밀")
    for target in (world.work, other):  # its own space, and one that it read
        world.remote.calls.clear()
        world.remote.turns = [call("list_tasks", {}), call("list_spaces", {}), answer("ok")]
        meddler = Meddler(world.remote, lambda target=target: world.private(target), at=2)
        world.app.state.llm_factory = Factory(qwen3=world.local, claude_opus_5_5=meddler)
        run = post(world.client, world.work, "정리해", provider_id=world.cloud).json()["run"]
        done = wait_run(world.client, run["id"])
        assert done["status"] == "error" and done["error_text"].startswith("became_private")
        assert len(world.remote.calls) == 2  # the request that was already out, none after it
        world.private(target, False)


def test_a_space_made_private_while_the_summary_is_written(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def room(*_: Any) -> Room:
        return Room(prompt=20_000, history=3_000)

    monkeypatch.setattr(context_window, "room", room)
    writer = Writer()

    class Late:
        async def stream(self, messages: list[Msg], tools: Any) -> AsyncIterator[Event]:
            events = [e async for e in writer.stream(messages, tools)]
            if writer.asked:
                await asyncio.to_thread(world.private, world.work)
            for event in events:
                yield event

    world.app.state.llm_factory = Factory(Late())
    for i in range(20):
        run = post(world.client, world.work, f"질문 {i} {LONG}", provider_id=world.cloud)
        done = wait_run(world.client, run.json()["run"]["id"])
        if writer.asked:
            break
    assert done["status"] == "error" and len(writer.chats) == i  # pyright: ignore[reportPossiblyUnboundVariable]


# Where a text came from travels with it ----------------------------------------------------------


def test_a_quote_of_a_quote_stays_local(world: World) -> None:
    world.ask("할 일 뭐 있어?", call("list_tasks", {}), answer(f"{SECRET}이 있어요"))
    world.ask("짧게", answer(f"요약: {SECRET}"))  # read nothing itself
    world.ask("더 짧게", answer(SECRET))
    world.ask("고마워", answer("네"), cloud=True)
    assert SECRET not in world.sent()


def test_a_turn_in_a_space_made_public_is_told(world: World) -> None:
    world.ask("오늘 일기", answer("잘 썼어요"), space_id=world.diary)
    world.private(world.diary, False)
    world.ask("고마워", answer("네"), cloud=True, space_id=world.diary)
    assert "잘 썼어요" in world.sent()


def test_what_came_from_a_space_made_private_later_stays_local(
    world: World, drivers: list[Pages]
) -> None:
    other = space(world.client, "other")["id"]
    world.task(other, "나중 비밀")
    later = datetime.now(UTC) + timedelta(hours=2)
    world.ask(
        "정리해 줘",
        call("list_tasks", {"space_id": other}),
        call("remember", {"content": "나중 비밀은 금요일"}),
        call("create_task", {"title": "나중 비밀 준비"}),
        call("create_event", {"title": "나중 비밀 회의", "start_date": "2026-12-28"}),
        call("schedule_follow_up", {"prompt": "나중 비밀 했어?", "due_at": later.isoformat()}),
        call("create_draft", {"title": "초안", "content": "나중 비밀"}),
        call("browser_open", {"url": "https://later.example/"}),
        answer("했어요"),
    )
    world.private(other)
    client = world.client
    looks = [call(name, {}) for name in ("recall", "list_tasks", "list_events", "browser_read")]
    run = world.ask("뭐가 있어?", *looks, answer("네"), cloud=True)
    assert run["status"] == "done", run["error_text"]
    assert world.results(run)[:3] == [[], [], []] and "error" in world.results(run)[3]
    world.portal(world.app.state.follow_ups.tick, later + timedelta(minutes=1))
    [question] = client.get(f"{API}/follow-ups", params={"status": "all"}).json()
    asked = question["asked_message_id"]
    world.ask("그건 됐고", answer("네"), cloud=True, thread_id=asked)
    [draft] = client.get(f"{API}/spaces/{world.work}/drafts").json()
    bot = {"name": "sky", "display_name": "sky", "provider_id": world.cloud}
    made = client.post(f"{API}/bots", json=bot).json()
    handoff = {"bot_id": made["id"], "instruction": "봐줘"}
    assert client.post(f"{API}/drafts/{draft['id']}/handoff", json=handoff).status_code == 403
    assert "나중 비밀" not in world.sent() and "later.example" not in world.sent()


def test_moving_a_task_out_of_a_private_space_is_the_users_decision(world: World) -> None:
    mine = world.task(world.diary, "옮긴 할 일")
    world.client.patch(f"{API}/tasks/{mine}", json={"space_id": world.work})
    copied = world.ask(
        "일기 할 일을 업무로 옮겨 줘",
        call("list_tasks", {}),
        call("create_task", {"title": SECRET}),
        answer("네"),
    )
    assert copied["status"] == "done"  # stored with its sources, so nothing to ask
    looks = [call("list_tasks", {}), answer("네")]
    world.ask("업무 할 일은?", *looks, cloud=True, space_id=space(world.client, "x")["id"])
    assert "옮긴 할 일" in world.sent() and SECRET not in world.sent()


def test_changing_the_state_of_a_task_marks_nothing(world: World) -> None:
    mine = world.task(world.work, "보고서")
    done = call("update_task", {"task_id": mine, "status": "done"})
    world.ask("끝냈어", call("list_tasks", {}), done, answer("네"))
    world.ask("뭐 했지?", call("list_tasks", {}), answer("네"), cloud=True)
    assert "보고서" in world.sent()


def test_what_an_artifact_asks_for_keeps_its_sources(world: World) -> None:
    draws = call("render_artifact", {"title": "표", "kind": "html", "code": SECRET})
    run = world.ask("그려 줘", call("list_tasks", {}), draws, answer("네"))
    step = [s for s in run["steps"] if s["tool_name"] == "render_artifact"][0]["id"]
    client, asked = world.client, {"source_step_id": step}
    world.fresh()
    task = {"space_id": world.work, "title": SECRET}
    assert client.post(f"{API}/tasks", params=asked, json=task).status_code == 201
    message = f"{API}/spaces/{world.work}/messages"
    pinned = {"body": SECRET, "provider_id": world.cloud}
    assert client.post(message, params=asked, json=pinned).status_code == 403
    world.ask("할 일은?", call("list_tasks", {}), answer("네"), cloud=True)
    assert SECRET not in world.sent()


@pytest.mark.unknown_sources
def test_an_unknown_origin_is_private_only_if_there_is_something_private(world: World) -> None:
    """An answer whose run is not recorded: nobody can say what it was told."""

    def orphan() -> None:
        with sqlite3.connect(world.app.state.settings.db_file) as db:
            db.execute(
                "INSERT INTO message (id, space_id, role, body, created_at) "
                "VALUES (?, ?, 'assistant', '누가 한 말', '2026-01-01 00:00:00')",
                (str(uuid.uuid4()), world.work),
            )

    orphan()
    world.ask("뭐라고?", answer("네"), cloud=True)
    assert "누가 한 말" not in world.sent()
    [task] = world.client.get(f"{API}/tasks", params={"space_id": world.diary}).json()
    world.client.delete(f"{API}/tasks/{task['id']}")
    assert world.client.delete(f"{API}/spaces/{world.diary}").status_code == 204
    world.ask("뭐라고?", answer("네"), cloud=True)
    assert "누가 한 말" not in world.sent()  # it may be from the one that is gone
    with sqlite3.connect(world.app.state.settings.db_file) as db:
        db.execute("DELETE FROM event_log WHERE object_type = 'space'")
    world.ask("뭐라고?", answer("네"), cloud=True)
    assert "누가 한 말" in world.sent()  # there never was a private one: as before


# The browser in the user's own hands ----------------------------------------------------------


@pytest.mark.parametrize("where", ["the same space", "a private space", "no space"])
def test_a_page_the_user_moved_to_belongs_to_where_the_user_was(
    world: World, drivers: list[Pages], where: str
) -> None:
    opens = call("browser_open", {"url": "https://news.example/"})
    world.ask("뉴스 열어", opens, answer("네"), cloud=True)
    browser = world.app.state.browser
    browser.control(True)
    was = {"the same space": world.work, "a private space": world.diary}.get(where)
    world.portal(browser.input, {"type": "goto", "url": "clinic.example", "space_id": was})
    browser.control(False)
    run = world.ask("읽어 줘", call("browser_read", {}), answer("네"), cloud=True)
    seen = "clinic.example" in json.dumps(world.results(run))
    assert seen == (where == "the same space")


def test_the_browser_is_shared_by_public_spaces(world: World, drivers: list[Pages]) -> None:
    opens = call("browser_open", {"url": "https://news.example/"})
    world.ask("뉴스 열어", opens, answer("네"))
    world.fresh()
    run = world.ask("읽어 줘", call("browser_read", {}), answer("네"), cloud=True)
    assert "news.example" in world.results(run)[0]["page"] and len(drivers) == 1


def test_a_public_turn_does_not_take_on_a_private_browser(
    world: World, drivers: list[Pages]
) -> None:
    mine = call("browser_open", {"url": "https://clinic.example/mine"})
    world.ask("열어", mine, answer("네"), space_id=world.diary)
    news = call("browser_open", {"url": "https://news.example/"})
    world.ask("뉴스 열어", news, answer("뉴스예요"))
    assert len(drivers) == 2
    world.ask("고마워", answer("네"), cloud=True)
    assert "뉴스예요" in world.sent()


def test_what_a_private_turn_types_marks_the_page(world: World, drivers: list[Pages]) -> None:
    opens = call("browser_open", {"url": "https://search.example/"})
    types = call("browser_type", {"ref": "e1", "text": SECRET})
    world.local.turns = [call("list_tasks", {}), opens, types, answer("찾았어요")]
    posted = post(world.client, world.work, "검색해 줘").json()["run"]
    wait_run(world.client, posted["id"], "waiting_approval")  # a website keeps no sources
    [card] = world.client.get(f"{API}/approvals", params={"status": "pending"}).json()
    world.client.post(f"{API}/approvals/{card['id']}/resolve", json={"approve": True})
    wait_run(world.client, posted["id"])
    world.fresh()
    world.ask("뭐라고 써 있어?", call("browser_read", {}), answer(SECRET))
    world.ask("고마워", answer("네"), cloud=True)
    assert SECRET not in world.sent()


# Answers from before the sources ----------------------------------------------------------------


def migrate(settings: Settings) -> None:
    """Forgets the sources and works them out as the migration does."""
    script = BACKEND / "alembic/versions/1ff9cb7b54ee_sources.py"
    migration = runpy.run_path(str(script))
    engine = sa.create_engine(f"sqlite:///{settings.db_file}")
    with engine.begin() as connection:
        for table in migration["TABLES"]:
            connection.execute(sa.text(f"UPDATE {table} SET sources = '[\"unknown\"]'"))
        migration["find_sources"](connection)
    engine.dispose()


def test_the_migration_finds_what_old_turns_were_told(
    world: World, settings: Settings, drivers: list[Pages]
) -> None:
    later = datetime.now(UTC) + timedelta(hours=2)
    world.ask("업무는?", call("list_tasks", {"space_id": world.work}), answer("없어요"))
    world.ask(
        "할 일 뭐 있어?",
        call("list_tasks", {}),
        call("remember", {"content": f"{SECRET}은 금요일"}),
        call("create_task", {"title": f"{SECRET} 준비"}),
        call("create_event", {"title": f"{SECRET} 날", "start_date": "2026-12-28"}),
        call("schedule_follow_up", {"prompt": f"{SECRET} 갔어?", "due_at": later.isoformat()}),
        call("create_draft", {"title": "초안", "content": SECRET}),
        answer(f"{SECRET}이 있어요"),
    )
    world.ask("짧게", answer(f"요약: {SECRET}"))
    sources = "SELECT id, sources FROM {} ORDER BY id"
    tables = ("agent_run", "message", "memory", "task", "event", "follow_up", "draft")

    def stored() -> dict[str, list[tuple[str, set[str]]]]:
        with sqlite3.connect(settings.db_file) as db:
            return {
                t: [(i, set(json.loads(s))) for i, s in db.execute(sources.format(t))]
                for t in tables
            }

    before = stored()
    migrate(settings)
    assert stored() == before  # nothing lost, nothing more than was so
    world.ask("고마워", answer("네"), cloud=True)
    assert SECRET not in world.sent() and "업무는?" in world.sent()


def test_the_migration_follows_a_page_that_was_typed_into(
    world: World, settings: Settings, drivers: list[Pages]
) -> None:
    opens = call("browser_open", {"url": "https://search.example/"})
    world.ask("검색 열어", opens, answer("열었어요"))
    types = call("browser_type", {"ref": "e1", "text": "x"})
    world.ask("일기 봐", call("list_tasks", {}), answer("네"), space_id=world.diary)
    world.local.turns = [types, answer("네")]
    posted = post(world.client, world.diary, "써 줘").json()["run"]
    wait_run(world.client, posted["id"], "waiting_approval")
    [card] = world.client.get(f"{API}/approvals", params={"status": "pending"}).json()
    world.client.post(f"{API}/approvals/{card['id']}/resolve", json={"approve": True})
    wait_run(world.client, posted["id"])
    world.fresh()
    world.ask("뭐라고 써 있어?", call("browser_read", {}), answer(SECRET))
    migrate(settings)
    world.ask("고마워", answer("네"), cloud=True)
    assert SECRET not in world.sent()


def test_the_migration_goes_on_past_unreadable_records(world: World, settings: Settings) -> None:
    broken = world.ask("이상한 답", call("list_spaces", {}), answer("깨진 기록"))
    fine = space(world.client, "fine")["id"]
    world.ask("좋은 답", answer("멀쩡해요"), space_id=fine)
    with sqlite3.connect(settings.db_file) as db:
        db.execute(
            "UPDATE agent_run_step SET result_json = '{\"id\": ' WHERE run_id = ? "
            "AND kind = 'tool_result'",
            (broken["id"],),
        )
        db.execute(
            "UPDATE agent_run SET router_decision_json = '{oops' WHERE id = ?", (broken["id"],)
        )
        db.execute("DELETE FROM agent_run_step WHERE result_json IS NULL AND kind = 'status'")
    migrate(settings)
    with sqlite3.connect(settings.db_file) as db:
        db.execute("UPDATE agent_run SET router_decision_json = '{}' WHERE id = ?", (broken["id"],))
        db.execute("UPDATE agent_run_step SET result_json = NULL WHERE run_id = ?", (broken["id"],))
    world.ask("고마워", answer("네"), cloud=True)
    world.ask("고마워", answer("네"), cloud=True, space_id=fine)
    assert "깨진 기록" not in world.sent() and "멀쩡해요" in world.sent()


STEPS: list[tuple[list[tuple[str, Any]], bool]] = [
    ([("browser_open", {"url": "https://a.example/", "page": "x"})], True),
    ([("browser_open", {"page": "x"}), ("browser_back", {"error": "x"})], False),
    ([("browser_open", None)], False),
    ([("browser_read", {"error": "x"})], False),
    ([("list_tasks", None)], False),
    ([("list_tasks", [])], True),
    ([("list_tasks", ["x"])], False),
    ([("list_tasks", [{"title": "x"}])], False),
    ([("list_tasks", {"error": "x"})], True),
    ([("delete_task", {"deleted": "x"})], True),
    ([("a tool that is gone", {"ok": True})], False),
    ([("list_tasks", ...)], False),  # called, and no result kept
]


@pytest.mark.parametrize(("steps", "judged"), STEPS)
def test_the_migration_says_unknown_when_it_cannot_judge(
    world: World, settings: Settings, steps: list[tuple[str, Any]], judged: bool
) -> None:
    run = world.ask("봐 줘", answer("이렇대요"))["id"]
    with sqlite3.connect(settings.db_file) as db:
        for seq, (tool, result) in enumerate(steps):
            for kind in ("tool_call", "tool_result")[: 1 if result is ... else 2]:
                raw = json.dumps(result) if kind == "tool_result" and result is not None else None
                row = (str(uuid.uuid4()), run, seq, kind, tool, raw)
                db.execute(
                    "INSERT INTO agent_run_step (id, run_id, seq, kind, tool_name, result_json, "
                    "created_at) VALUES (?, ?, ?, ?, ?, ?, '2026-01-01 00:00:00')",
                    row,
                )
    migrate(settings)
    world.ask("고마워", answer("네"), cloud=True)
    assert ("이렇대요" in world.sent()) == judged


SHAPES: list[Any] = [
    *(None, 7, "x", b"\xff\xfe", "[]", "7", '"x"', "[[1], {}]", '{"id": ["a"]}', "[" * 100_000),
    *(
        json.dumps([{"space_id": v, "scope": v, "source_space_id": v, "id": v, "comment_id": v}])
        for v in (["a"], {"a": 1}, 7, True, "\ud800", [], 1e400)
    ),
    '{"classification": ["a"], "private": [], "locality": {}, "question": [1]}',
]


@pytest.mark.parametrize("shape", SHAPES, ids=lambda s: repr(s)[:60])
def test_no_stored_value_stops_the_migration(
    world: World, settings: Settings, drivers: list[Pages], shape: Any
) -> None:
    later = (datetime.now(UTC) + timedelta(hours=2)).isoformat()
    turns = [
        call("recall", {}),
        call("remember", {"content": "x"}),
        call("schedule_follow_up", {"prompt": "x", "due_at": later}),
        call("create_draft", {"title": "x", "content": "x"}),
        call("ask_decision", {"question": "q", "options": ["a", "b"]}),
        call("browser_open", {"url": "https://a.example"}),
    ]
    world.ask("다 해 줘", *turns, answer("이렇대요"))
    values = {
        "agent_run": ["router_decision_json"],
        "agent_run_step": ["result_json", "args_json"],
        "approval": ["payload_json"],
        "event_log": ["before_json", "after_json"],
        "message": ["body"],
        "follow_up": ["prompt"],
        "memory": ["scope", "source_space_id", "source_message_id"],
        "draft": ["source_message_id", "source_step_id"],
    }
    with sqlite3.connect(settings.db_file) as db:
        for table, columns in values.items():
            for column in columns:
                with contextlib.suppress(sqlite3.IntegrityError):  # NOT NULL
                    db.execute(f"UPDATE {table} SET {column} = ?", (shape,))
    migrate(settings)
    with sqlite3.connect(settings.db_file) as db:  # by itself: it decides what is read
        db.execute("UPDATE agent_run_step SET tool_name = ?", (shape,))
    migrate(settings)
    with sqlite3.connect(settings.db_file) as db:
        for (raw,) in db.execute("SELECT sources FROM agent_run"):
            assert UNKNOWN in json.loads(raw)


@pytest.mark.unknown_sources
def test_what_was_logged_before_the_sources_can_be_undone(world: World, settings: Settings) -> None:
    client, task = world.client, world.task(world.work, "처음")
    client.patch(f"{API}/tasks/{task}", json={"title": "나중"})
    gone = world.task(world.work, "지운 것")
    client.delete(f"{API}/tasks/{gone}")
    kept = [world.diary, world.work]
    with sqlite3.connect(settings.db_file) as db:
        for column in ("before_json", "after_json"):
            db.execute(f"UPDATE event_log SET {column} = json_remove({column}, '$.sources')")
        db.execute("UPDATE task SET sources = ? WHERE id = ?", (json.dumps(kept), task))

    def undo(object_id: str) -> int:
        entries = client.get(f"{API}/events-log", params={"limit": 50}).json()
        entry = next(e for e in entries if e["object_id"] == object_id and not e["undone_at"])
        return client.post(f"{API}/events-log/{entry['id']}/undo").status_code

    assert undo(task) == 200
    row = next(t for t in client.get(f"{API}/tasks").json() if t["id"] == task)
    assert row["title"] == "처음"
    with sqlite3.connect(settings.db_file) as db:
        [(raw,)] = db.execute("SELECT sources FROM task WHERE id = ?", (task,)).fetchall()
    assert json.loads(raw) == kept
    assert undo(gone) == 200


# The gate -----------------------------------------------------------------------------------------


@pytest.mark.parametrize("when", ["while the history is read", "just before the request"])
def test_the_space_made_private_before_the_first_request(
    world: World, monkeypatch: pytest.MonkeyPatch, when: str
) -> None:
    def flips(original: Any) -> Any:
        async def first(*args: Any) -> Any:
            out = await original(*args)
            await asyncio.to_thread(world.private, world.work)
            return out

        return first

    if when.startswith("while"):
        monkeypatch.setattr(turn_record, "records", flips(turn_record.records))
    else:
        monkeypatch.setattr(_Hooks, "told", flips(_Hooks.told))
    run = world.ask("정리해", answer("네"), cloud=True)
    assert run["error_text"].startswith("became_private") and not world.remote.calls
