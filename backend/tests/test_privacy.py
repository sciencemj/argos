"""What a cloud model must never be sent although the conversation's space is public."""

import asyncio
import json
import runpy
import sqlite3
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

from argos import context_window
from argos.agent_browser import BrowserError
from argos.config import Settings
from argos.context_window import Room
from argos.main import create_app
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

    async def goto(self, url: str) -> None:
        if "down" in url:
            raise RuntimeError(f"Page.goto: net::ERR_FAILED at {url}\nCall log:\n")
        self.history.append(url)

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
    (browser.browsers / "chromium_headless_shell-1").mkdir(parents=True, exist_ok=True)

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
    assert all("no page of this conversation" in r["error"] for r in results[: len(LOOKS)])
    assert "news.example" in results[-1]["page"]
    assert "clinic" not in world.sent() and "clinic" not in json.dumps(run["steps"])
    # A new browser, not the old one with its history and logins; the looks closed nothing.
    assert [d.history for d in drivers] == [
        ["https://clinic.example/mine"],
        ["https://news.example/"],
    ]
    assert drivers[0].done == [("close", None)]


def test_a_page_belongs_to_its_space(world: World, drivers: list[Pages]) -> None:
    other = space(world.client, "other")["id"]
    opens = call("browser_open", {"url": "https://news.example/"})
    world.ask("뉴스 열어", opens, answer("네"))
    run = world.ask("읽어 줘", LOOKS[1], answer("네"), cloud=True)
    assert "news.example" in world.results(run)[0]["page"]  # its own space's: as before
    run = world.ask("읽어 줘", LOOKS[1], answer("네"), space_id=other)
    assert "error" in world.results(run)[0]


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


def test_the_record_does_not_name_a_page_gone_back_to(world: World, drivers: list[Pages]) -> None:
    """Steps stored before pages had owners: the page may be from an earlier turn."""
    opens = call("browser_open", {"url": "https://news.example/"})
    run = world.ask("뉴스", opens, opens, call("browser_back", {}), answer("네"))
    with sqlite3.connect(world.app.state.settings.db_file) as db:
        db.execute(
            "UPDATE agent_run_step SET result_json = replace(result_json, 'news.example', "
            "'clinic.example') WHERE run_id = ? AND tool_name = 'browser_back'",
            (run["id"],),
        )
    world.ask("고마워", answer("네"), cloud=True)
    assert "went back a page: done" in world.sent() and "clinic" not in world.sent()


# What a local turn read --------------------------------------------------------------------


def test_an_answer_that_quotes_a_private_space_stays_local(world: World) -> None:
    world.ask("할 일 뭐 있어?", call("list_tasks", {}), answer(f"{SECRET}이 있어요"))
    world.ask("고마워", answer("네"), cloud=True)
    assert SECRET not in world.sent() and "할 일 뭐" not in world.sent()
    # One that read only public spaces is told as before...
    world.task(world.work, "보고서")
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
    run = world.ask("알려줘", call(tool, args), answer(SECRET))
    assert run["router_decision_json"]["local_only"], run["steps"]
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


def test_private_text_goes_into_a_public_task_only_when_the_user_agrees(world: World) -> None:
    copies = call("create_task", {"title": SECRET})
    world.local.turns = [call("list_tasks", {}), copies, answer("했어요")]
    posted = post(world.client, world.work, "할 일로 복사해 줘").json()["run"]
    wait_run(world.client, posted["id"], "waiting_approval")
    [card] = world.client.get(f"{API}/approvals", params={"status": "pending"}).json()
    assert card["payload_json"]["args"] == {"title": SECRET}
    world.client.post(f"{API}/approvals/{card['id']}/resolve", json={"approve": False})
    wait_run(world.client, posted["id"])
    # Not asked: a change without text, and one that stays in the private space.
    mine = world.task(world.work, "보고서")
    done = call("update_task", {"task_id": mine, "status": "done"})
    inside = call("create_task", {"title": SECRET, "space_id": world.diary})
    run = world.ask("끝냈어", call("list_tasks", {}), done, inside, answer("네"))
    assert run["status"] == "done"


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


# Answers from before the mark ------------------------------------------------------------------


def test_the_migration_marks_old_answers(world: World, settings: Settings) -> None:
    run = world.ask("할 일 뭐 있어?", call("list_tasks", {}), answer(f"{SECRET}이 있어요"))
    public = world.ask("업무는?", call("list_tasks", {"space_id": world.work}), answer("없어요"))
    with sqlite3.connect(settings.db_file) as db:
        db.execute(
            "UPDATE agent_run SET router_decision_json = "
            "json_remove(router_decision_json, '$.local_only', '$.spaces_read')"
        )
    world.ask("고마워", answer("네"), cloud=True)
    assert SECRET in world.sent()  # as it was
    world.remote.calls.clear()
    script = BACKEND / "alembic/versions/1ff9cb7b54ee_turns_that_stay_local.py"
    migration = runpy.run_path(str(script))
    engine = sa.create_engine(f"sqlite:///{settings.db_file}")
    with engine.begin() as connection:
        migration["mark_old_turns"](connection)
    engine.dispose()
    runs = {r["id"]: r["router_decision_json"] for r in world.client.get(f"{API}/runs").json()}
    assert runs[run["id"]]["local_only"] and not runs[public["id"]].get("local_only")
    world.ask("고마워", answer("네"), cloud=True)
    assert SECRET not in world.sent() and "업무는?" in world.sent()


def test_nobody_reads_a_page_only_the_user_opened(world: World, drivers: list[Pages]) -> None:
    browser, portal = world.app.state.browser, world.client.portal
    assert portal is not None
    browser.control(True)
    portal.call(browser.input, {"type": "goto", "url": "clinic.example"})
    browser.control(False)
    with pytest.raises(BrowserError, match="no page"):
        portal.call(browser.use, "r", "read", FakeDriver.snapshot, 1, world.work, True)
