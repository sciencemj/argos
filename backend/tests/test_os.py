"""OS shell: bots, memories, Today, Dreaming, the command bar, jobs/ledger filters, MCP."""

import asyncio
import json
import re
import time
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from anyio.from_thread import BlockingPortal
from fakes import Factory, FakeLLM, answer, call
from fastapi.testclient import TestClient
from test_agents import post, provider, set_router, space, wait_run

from argos import api_agents, drafts, i18n, services, tools
from argos.command import describe, parse_slash
from argos.config import Settings
from argos.dreaming import fingerprint
from argos.main import create_app
from argos.models import Approval, DreamSuggestion
from argos.runtime import Event, Msg, ToolSpec
from argos.services import ConflictError, InvalidError
from argos.today import events_on
from argos.tools import RecallArgs, ToolContext, recall

API = "/api/v1"
SEOUL = ZoneInfo("Asia/Seoul")


@pytest.fixture
def app_client(settings: Settings) -> Iterator[tuple[Any, TestClient]]:
    app = create_app(settings)
    # MCP's DNS-rebinding guard only lets loopback hosts in.
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        yield app, client


def portal(client: TestClient) -> BlockingPortal:
    assert client.portal is not None
    return client.portal


def spaces_by_slug(client: TestClient) -> dict[str, dict[str, Any]]:
    return {s["slug"]: s for s in client.get(f"{API}/spaces").json()}


def in_thread(client: TestClient, space_id: str, thread: str) -> list[dict[str, Any]]:
    params = {"thread": thread}
    return client.get(f"{API}/spaces/{space_id}/messages", params=params).json()


# Bots --------------------------------------------------------------------------------------


def test_bots_crud_and_the_stricter_permission_mode(app_client: tuple[Any, TestClient]) -> None:
    app, client = app_client
    local = provider(client, "ollama", "qwen3")
    body = {"name": "tutor", "display_name": "튜터", "provider_id": local["id"]}
    client.put(f"{API}/settings/full-auto", json={"allowed": True})
    created = client.post(f"{API}/bots", json={**body, "permission_mode": "full_auto"})
    assert created.status_code == 201, created.text
    bot = created.json()
    assert client.post(f"{API}/bots", json=body).json()["code"] == "duplicate"
    missing = client.post(f"{API}/bots", json={**body, "name": "x", "provider_id": "nope"})
    assert missing.status_code == 404
    assert client.post(f"{API}/bots", json={**body, "name": "Bad Name"}).status_code == 422

    # The bot asks for full_auto, but its space says ask: the stricter one wins.
    strict = space(client, "strict", permission_mode="ask")
    app.state.llm_factory = Factory(FakeLLM(answer("네")))
    run = post(client, strict["id"], "안녕", bot_id=bot["id"]).json()["run"]
    assert run["permission_mode"] == "ask" and run["bot_id"] == bot["id"]
    wait_run(client, run["id"])

    patched = client.patch(f"{API}/bots/{bot['id']}", json={"display_name": "선생님"}).json()
    assert patched["display_name"] == "선생님"
    assert [b["name"] for b in client.get(f"{API}/bots").json()] == ["tutor"]
    assert client.delete(f"{API}/bots/{bot['id']}").status_code == 204
    assert client.get(f"{API}/bots").json() == []


# Memories ----------------------------------------------------------------------------------


def test_memories_crud_and_the_remember_recall_tools(app_client: tuple[Any, TestClient]) -> None:
    app, client = app_client
    secret = space(client, "secret", private=True)
    open_space = space(client, "open")
    client.post(f"{API}/memories", json={"content": "커피는 디카페인"})
    client.post(
        f"{API}/memories", json={"content": "비밀 프로젝트 코드명", "space_id": secret["id"]}
    )
    assert (
        client.post(f"{API}/memories", json={"content": "x", "space_id": "no"}).status_code == 404
    )
    scoped = client.get(f"{API}/memories", params={"space_id": secret["id"]}).json()
    assert [m["content"] for m in scoped] == ["비밀 프로젝트 코드명"]

    # A turn's model saves a memory with the remember tool (logged as the agent).
    provider(client, "ollama", "qwen3")
    set_router(client, adapter="rule")
    llm = FakeLLM(
        call("remember", {"content": "시험은 금요일", "space_id": open_space["id"]}),
        answer("기억할게요"),
    )
    app.state.llm_factory = Factory(llm)
    run = wait_run(client, post(client, open_space["id"], "시험은 금요일이야").json()["run"]["id"])
    assert run["status"] == "done", run["error_text"]
    log = client.get(f"{API}/events-log", params={"object_type": "memory"}).json()
    assert log[0]["actor"] == "agent:argos"

    async def recalled(cloud: bool, **args: Any) -> list[str]:
        ctx = ToolContext(app.state.sessionmaker, app.state.hub, "agent:t", open_space["id"], cloud)
        return [m["content"] for m in await recall(ctx, RecallArgs(**args))]

    assert portal(client).call(lambda: recalled(False, query="코드명")) == ["비밀 프로젝트 코드명"]
    # A cloud model never recalls a private space's memories.
    assert portal(client).call(lambda: recalled(True, query="코드명")) == []
    scoped_open = portal(client).call(lambda: recalled(False, space_id=open_space["id"]))
    assert scoped_open == ["시험은 금요일", "커피는 디카페인"]

    memory_id = scoped[0]["id"]
    assert client.delete(f"{API}/memories/{memory_id}").status_code == 204
    assert client.get(f"{API}/memories", params={"q": "코드명"}).json() == []


# Today -------------------------------------------------------------------------------------


def test_today_briefing_reads_the_day_from_the_database(app_client: tuple[Any, TestClient]) -> None:
    _, client = app_client
    target = space(client, "class")
    now = datetime.now(SEOUL)
    today = now.date()

    def at(days: int, hour: int) -> str:
        midnight = datetime.combine(today + timedelta(days=days), datetime.min.time(), SEOUL)
        return (midnight + timedelta(hours=hour)).isoformat()

    def event(title: str, **fields: Any) -> None:
        r = client.post(f"{API}/events", json={"space_id": target["id"], "title": title, **fields})
        assert r.status_code == 201, r.text

    event("오후 회의", starts_at=at(0, 15), ends_at=at(0, 16))
    event("아침 수업", starts_at=at(0, 9), ends_at=at(0, 10))
    event("종일 행사", start_date=today.isoformat(), end_date=(today + timedelta(1)).isoformat())
    event("내일 일정", starts_at=at(1, 9))
    weekday = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"][today.weekday()]
    event(
        "매주 세미나",
        starts_at=at(-7, 13),
        ends_at=at(-7, 14),
        rrule=f"FREQ=WEEKLY;BYDAY={weekday}",
    )
    event(
        "지난 주기",
        starts_at=at(-14, 11),
        rrule=f"FREQ=WEEKLY;UNTIL={(today - timedelta(3)):%Y%m%d}",
    )

    def task(title: str, **fields: Any) -> dict[str, Any]:
        r = client.post(f"{API}/tasks", json={"space_id": target["id"], "title": title, **fields})
        return r.json()

    task("지난 마감", due_at=at(-1, 10))
    task("오늘 마감", due_at=at(0, 20))
    task("다음 주", due_at=at(7, 9))
    task("마감 없음")
    task("끝낸 일", status="done")

    brief = client.get(f"{API}/today").json()
    assert brief["day"] == today.isoformat()
    assert [e["title"] for e in brief["events"]] == [
        "종일 행사",
        "아침 수업",
        "매주 세미나",
        "오후 회의",
    ]
    seminar = next(e for e in brief["events"] if e["title"] == "매주 세미나")
    assert datetime.fromisoformat(seminar["starts_at"]).astimezone(SEOUL).date() == today
    assert [t["title"] for t in brief["due_tasks"]] == ["지난 마감", "오늘 마감"]
    assert [t["title"] for t in brief["done_tasks"]] == ["끝낸 일"]
    assert brief["today_space_id"] == spaces_by_slug(client)["today"]["id"]


# Dreaming ----------------------------------------------------------------------------------

IDEAS = {
    "suggestions": [
        {"title": f"제안 {n}", "body": "이유", "prompt": f"제안 {n}을 해줘"} for n in range(4)
    ]
}


def test_dreaming_is_local_only(app_client: tuple[Any, TestClient]) -> None:
    app, client = app_client
    provider(client, "anthropic", "claude-opus-5-5", api_key="k")
    provider(client, "ollama", "gpt-oss:120b-cloud")  # runs on ollama.com
    factory = Factory(FakeLLM(answer(json.dumps(IDEAS))))
    app.state.llm_factory = factory
    out = client.post(f"{API}/today/dream").json()
    assert out == {"created": [], "skipped": "no_local_provider"}
    assert factory.built == []  # nothing was sent anywhere


def test_dreaming_caps_dedupes_expires_and_resolves(app_client: tuple[Any, TestClient]) -> None:
    app, client = app_client
    local = provider(client, "ollama", "qwen3")
    provider(client, "anthropic", "claude-opus-5-5", api_key="k")
    llm = FakeLLM(answer(json.dumps(IDEAS)), answer("```json\n" + json.dumps(IDEAS) + "\n```"))
    factory = Factory(llm)
    app.state.llm_factory = factory
    client.post(
        f"{API}/tasks",
        json={"space_id": spaces_by_slug(client)["personal"]["id"], "title": "보고서 초안"},
    )

    first = client.post(f"{API}/today/dream").json()
    assert [s["title"] for s in first["created"]] == ["제안 0", "제안 1", "제안 2"]
    assert factory.built == [(local["id"], "qwen3")]
    assert "보고서 초안" in llm.calls[0][1].content  # the snapshot
    second = client.post(f"{API}/today/dream").json()
    assert [s["title"] for s in second["created"]] == ["제안 3"]  # the other three are known
    assert fingerprint("제안  0!") == fingerprint("제안 0")

    jobs = client.get(f"{API}/jobs", params={"kind": "dreaming"}).json()
    assert len(jobs) == 2 and jobs[0]["status"] == "done" and "제안 1개" in jobs[0]["log"]

    pending = client.get(f"{API}/today").json()["suggestions"]
    client.put(f"{API}/settings/full-auto", json={"allowed": True})
    here = {"permission_mode": "full_auto"}
    client.patch(f"{API}/spaces/{spaces_by_slug(client)['today']['id']}", json=here)
    accepted = client.post(f"{API}/today/dream/{pending[0]['id']}/accept").json()
    assert accepted["posted"]["run"]["permission_mode"] == "auto_edit"  # a model wrote it
    assert accepted["suggestion"]["status"] == "accepted"
    assert accepted["suggestion"]["prompt"] == pending[0]["prompt"]
    assert accepted["space_id"] == spaces_by_slug(client)["today"]["id"]
    again = client.post(f"{API}/today/dream/{pending[0]['id']}/accept")
    assert again.status_code == 409 and again.json()["code"] == "dream_resolved"
    dismissed = client.post(f"{API}/today/dream/{pending[1]['id']}/dismiss").json()
    assert dismissed["status"] == "dismissed"

    async def age(suggestion_id: str) -> None:
        async with app.state.sessionmaker() as session:
            row = await session.get(DreamSuggestion, suggestion_id)
            row.expires_at = datetime.now(UTC) - timedelta(minutes=1)
            await session.commit()
        async with app.state.sessionmaker() as session:
            await app.state.dreamer.expire(session)

    portal(client).call(age, pending[2]["id"])
    left = client.get(f"{API}/today").json()["suggestions"]
    assert [s["id"] for s in left] == [pending[3]["id"]]
    expired = client.post(f"{API}/today/dream/{pending[2]['id']}/dismiss")
    assert expired.json()["code"] == "dream_resolved"


def test_dreaming_interval_setting_and_tick(app_client: tuple[Any, TestClient]) -> None:
    app, client = app_client
    provider(client, "ollama", "qwen3")
    app.state.llm_factory = Factory(FakeLLM(answer(json.dumps(IDEAS))))
    assert client.get(f"{API}/today/dream/config").json() == {"interval_hours": 0}
    dreamer = app.state.dreamer
    assert portal(client).call(dreamer.tick, -1e9) == -1e9  # off: never runs
    assert client.put(f"{API}/today/dream/config", json={"interval_hours": 6}).status_code == 200
    now = dreamer.clock()
    assert portal(client).call(dreamer.tick, now) == now  # not due yet
    ran = portal(client).call(dreamer.tick, now - 6 * 3600)
    assert ran > now and len(client.get(f"{API}/today").json()["suggestions"]) == 3


# Command bar -------------------------------------------------------------------------------


def test_slash_commands_parse_without_a_model() -> None:
    now = datetime(2026, 12, 6, 10, 0, tzinfo=SEOUL)
    task = parse_slash("/task 보고서 내일 14:00", "s", "Asia/Seoul", now)
    assert task is not None and task.title == "보고서"
    assert task.data["due_at"] == datetime(2026, 12, 7, 14, 0, tzinfo=SEOUL)
    event = parse_slash("/event 1/5 면담 9:30-10:00", "s", "Asia/Seoul", now)
    assert event is not None and event.data["starts_at"].date().isoformat() == "2027-01-05"
    all_day = parse_slash("/event 2026-12-24 파티", "s", "Asia/Seoul", now)
    assert all_day is not None and all_day.data["end_date"].isoformat() == "2026-12-25"
    until = parse_slash("/task 내일까지 보고서", "s", "Asia/Seoul", now)
    assert until is not None and until.title == "보고서"
    assert until.data["due_at"] == datetime(2026, 12, 7, 23, 59, tzinfo=SEOUL)
    words = parse_slash("/task 오늘의 회고 쓰기", "s", "Asia/Seoul", now)
    assert words is not None and words.title == "오늘의 회고 쓰기" and "due_at" not in words.data
    assert parse_slash("그냥 말", "s", "Asia/Seoul", now) is None
    for bad, code in [
        ("/event 날짜 없음", "command_date"),
        ("/nope x", "unknown_command"),
        ("/task", "command_empty"),
        ("/task x 25:00", "command_time"),
    ]:
        with pytest.raises(InvalidError) as caught:
            parse_slash(bad, "s", "Asia/Seoul", now)
        assert caught.value.code == code


def test_slash_commands_in_english() -> None:
    i18n.set_language("en")
    now = datetime(2026, 12, 6, 10, 0, tzinfo=SEOUL)
    for text, does in [
        ("/task Report tomorrow", "New task · Report · Due Dec 7, 23:59"),
        ("/task Report by Tomorrow at 18:00", "New task · Report · Due Dec 7, 18:00"),
        ("/task Today's review", "New task · Today's review"),
        ("/task Call the day after tomorrow", "New task · Call · Due Dec 8, 23:59"),
        ("/event Dentist today 14:00-15:30", "New event · Dentist · Dec 6, 14:00–15:30"),
        ("/event Party on 1/5", "New event · Party · Jan 5, all day"),
        ("/event 파티 내일", "New event · 파티 · Dec 7, all day"),
        ("/note Likes tea", "Save to memory · Likes tea"),
    ]:
        slash = parse_slash(text, "s", "Asia/Seoul", now)
        assert slash is not None and describe(slash, "Asia/Seoul") == does


def test_command_bar_searches_creates_and_starts_turns(app_client: tuple[Any, TestClient]) -> None:
    app, client = app_client
    target = space(client, "algo", name="알고리즘")
    client.post(f"{API}/tasks", json={"space_id": target["id"], "title": "알고리즘 과제"})
    client.post(f"{API}/bots", json={"name": "algo-bot", "display_name": "알고 봇"})

    preview = client.post(f"{API}/command", json={"text": "알고"}).json()
    assert preview["kind"] == "preview"
    assert [h["kind"] for h in preview["hits"]] == ["space", "bot", "task"]
    described = client.post(f"{API}/command", json={"text": "/task 숙제 내일"}).json()
    assert described["action"].startswith("할 일 만들기 · 숙제")
    assert (
        client.get(f"{API}/tasks", params={"space_id": target["id"]}).json()[0]["title"]
        == "알고리즘 과제"
    )

    made = client.post(
        f"{API}/command", json={"text": "/task 숙제 내일", "space_id": target["id"], "run": True}
    ).json()
    assert made["kind"] == "created" and made["created"]["object_type"] == "task"
    assert made["space_id"] == target["id"]
    note = client.post(f"{API}/command", json={"text": "/note 메모", "run": True}).json()
    assert note["created"]["object_type"] == "memory"
    assert client.get(f"{API}/memories").json()[0]["scope"] == "main"  # #today: main memory
    new_space = client.post(f"{API}/command", json={"text": "/space 알고리즘", "run": True}).json()
    assert spaces_by_slug(client)["알고리즘"]["id"] == new_space["space_id"]
    assert (
        client.post(f"{API}/command", json={"text": "/space 알고리즘", "run": True}).status_code
        == 200
    )
    assert "알고리즘-2" in spaces_by_slug(client)
    bad = client.post(f"{API}/command", json={"text": "/event 무엇", "run": True})
    assert bad.status_code == 422 and bad.json()["code"] == "command_date"

    # Plain text: an agent turn in #today.
    provider(client, "ollama", "qwen3")
    set_router(client, adapter="rule")
    app.state.llm_factory = Factory(FakeLLM(answer("좋아요")))
    turn = client.post(f"{API}/command", json={"text": "오늘 뭐 해야 해?", "run": True}).json()
    today_id = spaces_by_slug(client)["today"]["id"]
    assert turn["kind"] == "agent" and turn["space_id"] == today_id
    assert wait_run(client, turn["posted"]["run"]["id"])["status"] == "done"
    asked = turn["posted"]["message"]
    assert asked["thread_id"] == asked["id"]  # each command starts a conversation


# Process manager & ledger filters ----------------------------------------------------------


def test_jobs_and_event_log_filters(app_client: tuple[Any, TestClient]) -> None:
    app, client = app_client
    provider(client, "ollama", "qwen3")
    set_router(client, adapter="rule")
    target = space(client, "jobs")
    app.state.llm_factory = Factory(FakeLLM(call("create_task", {"title": "a"}), answer("ok")))
    run_id = post(client, target["id"], "할 일 a").json()["run"]["id"]
    wait_run(client, run_id)
    agents = client.get(f"{API}/jobs", params={"kind": "agent"}).json()
    assert [j["ref"] for j in agents] == [run_id]
    assert agents[0]["log"][0].startswith("ollama qwen3") and agents[0]["log"][-1] == "완료"
    assert client.get(f"{API}/jobs", params={"status": "running", "kind": "agent"}).json() == []
    assert {j["kind"] for j in client.get(f"{API}/jobs", params={"status": "running"}).json()} == {
        "timer"
    }

    by_agent = client.get(f"{API}/events-log", params={"actor": "agent"}).json()
    assert {e["actor"] for e in by_agent} == {"agent:argos"}
    by_user = client.get(f"{API}/events-log", params={"actor": "user"}).json()
    assert by_user and {e["actor"] for e in by_user} == {"user"}
    page = client.get(f"{API}/events-log", params={"limit": 2}).json()
    older = client.get(f"{API}/events-log", params={"limit": 2, "before_seq": page[-1]["seq"]})
    assert [e["seq"] for e in older.json()] == [page[-1]["seq"] - 1, page[-1]["seq"] - 2]


# MCP ---------------------------------------------------------------------------------------

MCP_HEADERS = {"accept": "application/json, text/event-stream", "content-type": "application/json"}


def rpc(client: TestClient, method: str, params: dict[str, Any], agent: str = "claude") -> Any:
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    response = client.post(f"/mcp?agent={agent}", headers=MCP_HEADERS, json=body)
    assert response.status_code == 200, response.text
    return response.json()


def tool(client: TestClient, name: str, args: dict[str, Any], agent: str = "claude") -> Any:
    result = rpc(client, "tools/call", {"name": name, "arguments": args}, agent)["result"]
    text = result["content"][0]["text"] if result["content"] else "null"
    return result.get("isError", False), (text if result.get("isError") else json.loads(text))


def test_mcp_serves_the_domain_tools_as_the_calling_agent(
    app_client: tuple[Any, TestClient],
) -> None:
    _, client = app_client
    secret = space(client, "secret", private=True)
    rpc(
        client,
        "initialize",
        {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "t", "version": "1"},
        },
    )
    names = {t["name"] for t in rpc(client, "tools/list", {})["result"]["tools"]}
    assert {"list_spaces", "create_task", "delete_task", "remember", "recall"} <= names
    schema = next(
        t for t in rpc(client, "tools/list", {})["result"]["tools"] if t["name"] == "create_task"
    )["inputSchema"]
    assert "title" in schema["required"] and "ctx" not in schema["properties"]

    error, spaces = tool(client, "list_spaces", {})
    assert not error and "secret" not in {s["slug"] for s in spaces}  # private: hidden
    error, created = tool(client, "create_task", {"title": "MCP 할 일"})
    assert not error and created["space_id"] == spaces_by_slug(client)["personal"]["id"]
    log = client.get(f"{API}/events-log", params={"object_type": "task"}).json()
    assert log[0]["actor"] == "agent:claude"
    error, _ = tool(client, "create_task", {"title": "x", "space_id": secret["id"]})
    assert error
    error, _ = tool(client, "create_task", {"title": ""})
    assert error  # argument validation reaches the agent as a tool error
    error, _ = tool(client, "list_tasks", {"status": "todo", "note": "extra"})
    assert not error  # what an outside agent adds is still left out, not refused


def test_mcp_deletes_only_after_the_users_approval(app_client: tuple[Any, TestClient]) -> None:
    _, client = app_client
    _, created = tool(client, "create_task", {"title": "지울 일"}, agent="codex")
    error, asked = tool(client, "delete_task", {"id": created["id"]}, agent="codex")
    assert not error and asked["status"] == "pending"
    assert [t["title"] for t in client.get(f"{API}/tasks").json()] == ["지울 일"]  # still there
    error, _ = tool(client, "delete_task", {"id": "nope"}, agent="codex")
    assert error  # no approval for something that does not exist

    pending = client.get(f"{API}/approvals", params={"status": "pending"}).json()
    assert len(pending) == 1 and pending[0]["payload_json"]["actor"] == "agent:codex"
    resolved = client.post(
        f"{API}/approvals/{asked['approval_id']}/resolve", json={"approve": True}
    )
    assert resolved.status_code == 200, resolved.text
    assert client.get(f"{API}/tasks").json() == []
    log = client.get(f"{API}/events-log", params={"object_type": "task"}).json()
    assert (log[0]["kind"], log[0]["actor"]) == ("object.deleted", "agent:codex")

    _, kept = tool(client, "create_task", {"title": "남길 일"})
    _, asked = tool(client, "delete_task", {"id": kept["id"]})
    client.post(f"{API}/approvals/{asked['approval_id']}/resolve", json={"approve": False})
    assert [t["title"] for t in client.get(f"{API}/tasks").json()] == ["남길 일"]


# Review fixes ------------------------------------------------------------------------------


def test_dreaming_snapshot_never_holds_private_space_content(
    app_client: tuple[Any, TestClient],
) -> None:
    """An accepted suggestion becomes a #today turn the router may send to the cloud, so
    nothing of a private space may reach the Dreaming model's snapshot."""
    app, client = app_client
    provider(client, "ollama", "qwen3")
    secret = space(client, "secret", private=True)
    public = spaces_by_slug(client)["personal"]
    now = datetime.now(SEOUL)
    for target, title in [(secret, "비밀 과제"), (public, "공개 과제")]:
        client.post(f"{API}/tasks", json={"space_id": target["id"], "title": title})
        client.post(
            f"{API}/events",
            json={
                "space_id": target["id"],
                "title": f"{title} 회의",
                "starts_at": (now + timedelta(hours=1)).isoformat(),
            },
        )
    client.post(f"{API}/memories", json={"content": "비밀 메모", "space_id": secret["id"]})
    client.post(f"{API}/memories", json={"content": "공개 메모"})
    llm = FakeLLM(answer(json.dumps(IDEAS)))
    app.state.llm_factory = Factory(llm)

    created = client.post(f"{API}/today/dream").json()["created"]
    snapshot = llm.calls[0][1].content
    assert "공개 과제" in snapshot and "공개 과제 회의" in snapshot and "공개 메모" in snapshot
    assert "비밀" not in snapshot and "secret" not in snapshot
    accepted = client.post(f"{API}/today/dream/{created[0]['id']}/accept").json()
    assert "비밀" not in accepted["suggestion"]["prompt"]


def test_cloud_recall_never_sees_memories_of_deleted_or_private_spaces(
    app_client: tuple[Any, TestClient],
) -> None:
    _, client = app_client
    secret = space(client, "secret", private=True)
    client.post(f"{API}/memories", json={"content": "비밀 메모", "space_id": secret["id"]})
    client.post(f"{API}/memories", json={"content": "공개 메모"})
    _, recalled = tool(client, "recall", {})
    assert [m["content"] for m in recalled] == ["공개 메모"]
    # Deleting the private space leaves its memory behind with a dangling scope.
    assert client.delete(f"{API}/spaces/{secret['id']}").status_code == 204
    _, recalled = tool(client, "recall", {"query": "메모"})
    assert [m["content"] for m in recalled] == ["공개 메모"]
    assert len(client.get(f"{API}/memories").json()) == 2  # the user still sees it


def test_an_mcp_approval_that_cannot_be_carried_out_is_marked_failed(
    app_client: tuple[Any, TestClient],
) -> None:
    _, client = app_client
    _, gone = tool(client, "create_task", {"title": "먼저 지워질 일"})
    _, asked = tool(client, "delete_task", {"id": gone["id"]})
    client.delete(f"{API}/tasks/{gone['id']}")
    resolved = client.post(
        f"{API}/approvals/{asked['approval_id']}/resolve", json={"approve": True}
    )
    assert resolved.status_code == 404

    target = space(client, "later-private")
    _, kept = tool(client, "create_task", {"title": "비공개가 될 일", "space_id": target["id"]})
    _, asked2 = tool(client, "delete_task", {"id": kept["id"]})
    client.patch(f"{API}/spaces/{target['id']}", json={"private": True})
    refused = client.post(
        f"{API}/approvals/{asked2['approval_id']}/resolve", json={"approve": True}
    )
    assert refused.status_code == 403 and refused.json()["code"] == "private_space"
    assert [t["title"] for t in client.get(f"{API}/tasks").json()] == ["비공개가 될 일"]

    statuses = {a["id"]: a["status"] for a in client.get(f"{API}/approvals").json()}
    assert statuses[asked["approval_id"]] == "failed"
    assert statuses[asked2["approval_id"]] == "failed"


def test_a_bot_never_loosens_the_app_wide_permission_mode(settings: Settings) -> None:
    settings.permission_mode = "ask"
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        local = provider(client, "ollama", "qwen3")
        body = {"name": "loose", "display_name": "느슨", "provider_id": local["id"]}
        client.put(f"{API}/settings/full-auto", json={"allowed": True})
        bot = client.post(f"{API}/bots", json={**body, "permission_mode": "full_auto"}).json()
        target = space(client, "inherits")  # no mode of its own: the app's "ask"
        app.state.llm_factory = Factory(FakeLLM(answer("네")))
        run = post(client, target["id"], "안녕", bot_id=bot["id"]).json()["run"]
        assert run["permission_mode"] == "ask"
        wait_run(client, run["id"])


def test_malformed_slash_dates_are_422_not_500(app_client: tuple[Any, TestClient]) -> None:
    _, client = app_client
    for text, code in [
        ("/task 숙제 2026-02-30", "command_date"),
        ("/event 회의 2026-13-01 10:00", "command_date"),
        ("/event 회의 2/30", "command_date"),
        ("/event 회의 내일 24:61", "command_time"),
    ]:
        for run in (False, True):
            response = client.post(f"{API}/command", json={"text": text, "run": run})
            assert response.status_code == 422, (text, response.text)
            assert response.json()["code"] == code


def test_a_malformed_stored_rrule_never_breaks_today(app_client: tuple[Any, TestClient]) -> None:
    _, client = app_client
    target = space(client, "rules")
    start = datetime.now(SEOUL).replace(microsecond=0)
    for title, rule in [
        ("깨진 간격", "FREQ=WEEKLY;INTERVAL=abc"),
        ("깨진 끝", "FREQ=DAILY;UNTIL=nonsense"),
        ("엉뚱한 규칙", "garbage"),
    ]:
        created = client.post(
            f"{API}/events",
            json={
                "space_id": target["id"],
                "title": title,
                "starts_at": start.isoformat(),
                "rrule": rule,
            },
        )
        assert created.status_code == 201
    response = client.get(f"{API}/today")
    assert response.status_code == 200
    # Unreadable rules fall back to the series' first day (today here).
    titles = {e["title"] for e in response.json()["events"]}
    assert {"깨진 간격", "깨진 끝", "엉뚱한 규칙"} <= titles


def test_private_events_are_filtered_inside_the_reading_query(
    app_client: tuple[Any, TestClient],
) -> None:
    """Dreaming reads events with the privacy filter in the same SELECT, so a space turning
    private between two reads cannot slip its events in."""
    app, client = app_client
    secret = space(client, "secret-events", private=True)
    public = spaces_by_slug(client)["personal"]
    start = datetime.now(SEOUL).replace(microsecond=0)
    for target, title in [(secret, "비밀 일정"), (public, "공개 일정")]:
        body = {"space_id": target["id"], "title": title, "starts_at": start.isoformat()}
        client.post(f"{API}/events", json=body)

    async def titles(public_only: bool) -> set[str]:
        async with app.state.sessionmaker() as session:
            found = await events_on(
                session, start.date(), "Asia/Seoul", public=set() if public_only else None
            )
            return {e.title for e in found}

    assert portal(client).call(titles, False) >= {"비밀 일정", "공개 일정"}
    shown = portal(client).call(titles, True)
    assert "공개 일정" in shown and "비밀 일정" not in shown


@pytest.mark.unknown_sources
def test_a_refused_turn_leaves_the_suggestion_pending(app_client: tuple[Any, TestClient]) -> None:
    app, client = app_client

    async def suggest() -> str:
        async with app.state.sessionmaker() as session:
            row = DreamSuggestion(
                title="정리",
                body="",
                prompt="할 일을 정리해 줘",
                fingerprint=fingerprint("정리"),
                status="pending",
                expires_at=datetime.now(UTC) + timedelta(hours=1),
            )
            session.add(row)
            await session.commit()
            return row.id

    dream_id = portal(client).call(suggest)
    today_id = spaces_by_slug(client)["today"]["id"]
    refused = client.post(f"{API}/today/dream/{dream_id}/accept")  # no model connection
    assert refused.status_code == 422 and refused.json()["code"] == "no_provider"
    assert [s["id"] for s in client.get(f"{API}/today").json()["suggestions"]] == [dream_id]
    assert client.get(f"{API}/spaces/{today_id}/threads").json() == []

    provider(client, "ollama", "qwen3")
    app.state.llm_factory = Factory(FakeLLM(answer("정리했어요")))
    accepted = client.post(f"{API}/today/dream/{dream_id}/accept").json()
    assert accepted["suggestion"]["status"] == "accepted"
    assert accepted["posted"]["message"]["body"] == "할 일을 정리해 줘"
    wait_run(client, accepted["posted"]["run"]["id"])
    assert client.get(f"{API}/today").json()["suggestions"] == []


def test_a_crash_while_carrying_out_an_mcp_approval_marks_it_failed(
    app_client: tuple[Any, TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    _, client = app_client
    _, task = tool(client, "create_task", {"title": "지울 일"})
    _, asked = tool(client, "delete_task", {"id": task["id"]})

    async def crash(*_: Any) -> None:
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(api_agents, "run_approved", crash)
    with pytest.raises(RuntimeError):
        client.post(f"{API}/approvals/{asked['approval_id']}/resolve", json={"approve": True})
    failed = client.get(f"{API}/approvals", params={"status": "failed"}).json()
    assert [a["id"] for a in failed] == [asked["approval_id"]]


@pytest.mark.unknown_sources
def test_retrying_accept_after_a_failed_run_start_posts_one_message(
    app_client: tuple[Any, TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    app, client = app_client
    provider(client, "ollama", "qwen3")
    app.state.llm_factory = Factory(FakeLLM(answer("정리했어요")))

    async def suggest() -> str:
        async with app.state.sessionmaker() as session:
            row = DreamSuggestion(
                title="정리",
                body="",
                prompt="할 일을 정리해 줘",
                fingerprint=fingerprint("정리"),
                status="pending",
                expires_at=datetime.now(UTC) + timedelta(hours=1),
            )
            session.add(row)
            await session.commit()
            return row.id

    dream_id = portal(client).call(suggest)
    runner = app.state.runner
    real_start = runner.start

    async def refuse(*_: Any, **__: Any) -> Any:
        raise ConflictError("too busy", "busy")

    monkeypatch.setattr(runner, "start", refuse)
    failed = client.post(f"{API}/today/dream/{dream_id}/accept")
    assert failed.status_code == 409
    today_id = spaces_by_slug(client)["today"]["id"]
    assert client.get(f"{API}/spaces/{today_id}/threads").json() == []

    monkeypatch.setattr(runner, "start", real_start)
    accepted = client.post(f"{API}/today/dream/{dream_id}/accept").json()
    wait_run(client, accepted["posted"]["run"]["id"])
    [thread] = client.get(f"{API}/spaces/{today_id}/threads").json()
    assert thread["id"] == accepted["posted"]["message"]["id"]  # a conversation of its own
    messages = in_thread(client, today_id, thread["id"])
    assert [m["body"] for m in messages if m["role"] == "user"] == ["할 일을 정리해 줘"]


def test_a_cancelled_mcp_approval_is_marked_failed(
    app_client: tuple[Any, TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    _, client = app_client
    _, task = tool(client, "create_task", {"title": "지울 일"})
    _, asked = tool(client, "delete_task", {"id": task["id"]})

    async def cancelled(*_: Any) -> None:
        raise asyncio.CancelledError

    monkeypatch.setattr(api_agents, "run_approved", cancelled)
    with pytest.raises(BaseException):  # noqa: B017 - the cancellation reaches the client
        client.post(f"{API}/approvals/{asked['approval_id']}/resolve", json={"approve": True})
    failed = client.get(f"{API}/approvals", params={"status": "failed"}).json()
    assert [a["id"] for a in failed] == [asked["approval_id"]]
    assert [t["title"] for t in client.get(f"{API}/tasks").json()] == ["지울 일"]


def test_a_run_no_job_picked_up_is_marked_error_not_left_queued(
    app_client: tuple[Any, TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    app, client = app_client
    provider(client, "ollama", "qwen3")
    app.state.llm_factory = Factory(FakeLLM(answer("네")))
    target = space(client, "jobless")

    def broken(*_: Any, **__: Any) -> Any:
        raise RuntimeError("supervisor is down")

    monkeypatch.setattr(app.state.runner.supervisor, "start", broken)
    with pytest.raises(RuntimeError):
        post(client, target["id"], "안녕")
    runs = client.get(f"{API}/runs", params={"space_id": target["id"]}).json()
    assert [r["status"] for r in runs if r["space_id"] == target["id"]] == ["error"]
    assert client.get(f"{API}/spaces/{target['id']}/messages").json() == []


@pytest.mark.unknown_sources
def test_a_cancelled_accept_reopens_the_suggestion_and_takes_the_message_back(
    app_client: tuple[Any, TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    app, client = app_client
    provider(client, "ollama", "qwen3")
    app.state.llm_factory = Factory(FakeLLM(answer("정리했어요")))

    async def suggest() -> str:
        async with app.state.sessionmaker() as session:
            row = DreamSuggestion(
                title="정리",
                body="",
                prompt="할 일을 정리해 줘",
                fingerprint=fingerprint("정리"),
                status="pending",
                expires_at=datetime.now(UTC) + timedelta(hours=1),
            )
            session.add(row)
            await session.commit()
            return row.id

    dream_id = portal(client).call(suggest)
    runner = app.state.runner
    real_start = runner.start

    async def cancelled(*_: Any, **__: Any) -> Any:
        raise asyncio.CancelledError

    monkeypatch.setattr(runner, "start", cancelled)
    with pytest.raises(BaseException):  # noqa: B017 - the cancellation reaches the client
        client.post(f"{API}/today/dream/{dream_id}/accept")
    today_id = spaces_by_slug(client)["today"]["id"]
    assert client.get(f"{API}/spaces/{today_id}/threads").json() == []
    assert [s["id"] for s in client.get(f"{API}/today").json()["suggestions"]] == [dream_id]

    monkeypatch.setattr(runner, "start", real_start)
    accepted = client.post(f"{API}/today/dream/{dream_id}/accept").json()
    wait_run(client, accepted["posted"]["run"]["id"])
    [thread] = client.get(f"{API}/spaces/{today_id}/threads").json()
    assert thread["id"] == accepted["posted"]["message"]["id"]  # a conversation of its own
    messages = in_thread(client, today_id, thread["id"])
    assert [m["body"] for m in messages if m["role"] == "user"] == ["할 일을 정리해 줘"]


@pytest.mark.parametrize("commits", [True, False])
def test_cancelling_an_approval_request_marks_failed_only_if_the_delete_did_not_commit(
    app_client: tuple[Any, TestClient], monkeypatch: pytest.MonkeyPatch, commits: bool
) -> None:
    app, client = app_client
    _, task = tool(client, "create_task", {"title": "지울 일"})
    _, asked = tool(client, "delete_task", {"id": task["id"]})
    real = api_agents.run_approved

    async def scenario() -> None:
        reached, gate = asyncio.Event(), asyncio.Event()

        async def slow(*args: Any) -> None:
            if commits:
                await real(*args)  # the delete is in the database...
            reached.set()
            await gate.wait()  # ...when the request gets cancelled
            if not commits:
                raise services.NotFoundError("task is gone")

        monkeypatch.setattr(api_agents, "run_approved", slow)
        async with app.state.sessionmaker() as session:
            approval = await services.resolve_approval(
                session, app.state.hub, asked["approval_id"], "approved", "user"
            )
        request = asyncio.ensure_future(
            api_agents.carry_out(
                approval,
                app.state.sessionmaker,
                app.state.hub,
                app.state.runner.registry,
                app.state.approval_work,
            )
        )
        await reached.wait()
        request.cancel()
        with pytest.raises(asyncio.CancelledError):
            await request
        gate.set()
        await asyncio.gather(*app.state.approval_work)

    portal(client).call(scenario)
    status = {a["id"]: a["status"] for a in client.get(f"{API}/approvals").json()}
    assert status[asked["approval_id"]] == ("approved" if commits else "failed")
    titles = [t["title"] for t in client.get(f"{API}/tasks").json()]
    assert titles == ([] if commits else ["지울 일"])


def test_a_run_committed_before_a_cancelled_start_is_marked_error(
    app_client: tuple[Any, TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cancelled right after the run's commit (before a job exists): not left queued."""
    app, client = app_client
    provider(client, "ollama", "qwen3")
    app.state.llm_factory = Factory(FakeLLM(answer("네")))
    target = space(client, "cut-off")
    runner = app.state.runner
    real_status = runner._status  # pyright: ignore[reportPrivateUsage]
    calls = 0

    def cancel_once(run: Any) -> None:
        nonlocal calls
        calls += 1
        if calls == 1:  # the first call follows the commit
            raise asyncio.CancelledError
        real_status(run)

    monkeypatch.setattr(runner, "_status", cancel_once)
    with pytest.raises(BaseException):  # noqa: B017 - the cancellation reaches the client
        post(client, target["id"], "안녕")
    runs = [r for r in client.get(f"{API}/runs").json() if r["space_id"] == target["id"]]
    assert [r["status"] for r in runs] == ["error"]
    assert client.get(f"{API}/spaces/{target['id']}/messages").json() == []


@pytest.mark.parametrize("when", ["finishes", "never", "after_commit"])
def test_shutdown_drains_approved_mcp_calls_before_closing_the_engine(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, when: str
) -> None:
    """An approved delete outliving its (cancelled) request: shutdown lets it finish
    within the grace period, else cancels it and marks the approval failed, before the
    engine closes. Cut off after its delete committed, it stays approved."""
    settings.shutdown_grace = 0.5
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        _, task = tool(client, "create_task", {"title": "지울 일"})
        _, asked = tool(client, "delete_task", {"id": task["id"]})
        real = api_agents.run_approved

        async def slow(*args: Any) -> None:
            if when == "after_commit":
                await real(*args)  # committed; the await returns after the grace period
                await asyncio.sleep(60)
            await asyncio.sleep(0.1 if when == "finishes" else 60)
            await real(*args)

        monkeypatch.setattr(api_agents, "run_approved", slow)

        async def cancelled_request() -> None:
            async with app.state.sessionmaker() as session:
                approval = await services.resolve_approval(
                    session, app.state.hub, asked["approval_id"], "approved", "user"
                )
            request = asyncio.ensure_future(
                api_agents.carry_out(
                    approval,
                    app.state.sessionmaker,
                    app.state.hub,
                    app.state.runner.registry,
                    app.state.approval_work,
                )
            )
            await asyncio.sleep(0)
            request.cancel()
            with pytest.raises(asyncio.CancelledError):
                await request

        portal(client).call(cancelled_request)
        assert len(app.state.approval_work) == 1  # still running when shutdown starts
    # Shutdown is over; read what it left behind through a fresh app.
    with TestClient(create_app(settings), base_url="http://127.0.0.1:8000") as client:
        status = {a["id"]: a["status"] for a in client.get(f"{API}/approvals").json()}
        titles = [t["title"] for t in client.get(f"{API}/tasks").json()]
    deleted = when != "never"
    assert status[asked["approval_id"]] == ("approved" if deleted else "failed")
    assert titles == ([] if deleted else ["지울 일"])


def test_two_approvals_for_one_target_only_the_one_that_deleted_stays_approved(
    app_client: tuple[Any, TestClient],
) -> None:
    """Both approved before either runs: the second finds the target gone and is failed,
    even though the ledger holds a delete of that target by the same agent after it."""
    app, client = app_client
    _, task = tool(client, "create_task", {"title": "두 번 지울 일"})
    _, first = tool(client, "delete_task", {"id": task["id"]})
    _, second = tool(client, "delete_task", {"id": task["id"]})

    async def both() -> None:
        approvals: list[Approval] = []
        async with app.state.sessionmaker() as session:
            for asked in (first, second):
                approvals.append(
                    await services.resolve_approval(
                        session, app.state.hub, asked["approval_id"], "approved", "user"
                    )
                )
        args = (app.state.sessionmaker, app.state.hub, app.state.runner.registry)
        await api_agents.carry_out(approvals[0], *args, app.state.approval_work)
        with pytest.raises(services.NotFoundError):
            await api_agents.carry_out(approvals[1], *args, app.state.approval_work)

    portal(client).call(both)
    status = {a["id"]: a["status"] for a in client.get(f"{API}/approvals").json()}
    assert status[first["approval_id"]] == "approved"
    assert status[second["approval_id"]] == "failed"
    assert client.get(f"{API}/tasks").json() == []


@pytest.mark.parametrize("cut", ["between_delete_and_stamp", "after_commit"])
def test_an_approved_delete_and_its_stamp_commit_together(
    app_client: tuple[Any, TestClient], monkeypatch: pytest.MonkeyPatch, cut: str
) -> None:
    """Cancelled between the delete and the approval stamp: neither commits (target kept,
    approval failed). Cancelled right after the one COMMIT: both stand (approved, gone)."""
    app, client = app_client
    _, task = tool(client, "create_task", {"title": "지울 일"})
    _, asked = tool(client, "delete_task", {"id": task["id"]})
    registry = app.state.runner.registry
    if cut == "between_delete_and_stamp":

        async def cancelled(*_: Any) -> None:
            raise asyncio.CancelledError

        monkeypatch.setattr(tools, "_stamp_approval", cancelled)
    else:
        delete = registry.get("delete_task")
        real = delete.fn

        async def then_cancelled(*args: Any) -> Any:
            await real(*args)
            raise asyncio.CancelledError

        monkeypatch.setattr(delete, "fn", then_cancelled)

    async def scenario() -> None:
        async with app.state.sessionmaker() as session:
            approval = await services.resolve_approval(
                session, app.state.hub, asked["approval_id"], "approved", "user"
            )
        with pytest.raises(asyncio.CancelledError):
            await api_agents.carry_out(
                approval, app.state.sessionmaker, app.state.hub, registry, app.state.approval_work
            )

    portal(client).call(scenario)
    status = {a["id"]: a["status"] for a in client.get(f"{API}/approvals").json()}
    titles = [t["title"] for t in client.get(f"{API}/tasks").json()]
    if cut == "after_commit":
        assert (status[asked["approval_id"]], titles) == ("approved", [])
    else:
        assert (status[asked["approval_id"]], titles) == ("failed", ["지울 일"])


# Sourced memories: provenance, confirmation, correction, expiry --------------------------


def test_an_inferred_memory_is_used_at_once_unless_the_setting_asks_first(
    app_client: tuple[Any, TestClient],
) -> None:
    _, client = app_client

    def save(content: str, **given: Any) -> tuple[str, str]:
        failed, saved = tool(client, "remember", {"content": content, **given})
        assert not failed
        return saved["origin"], saved["status"]

    url = f"{API}/memories/settings"
    assert client.get(url).json() == {"ask_first": False}
    assert save("차를 좋아한다", inferred=True) == ("inferred", "active")
    assert client.put(url, json={"ask_first": True}).json() == {"ask_first": True}
    assert save("아침형 인간", inferred=True) == ("inferred", "pending")
    assert save("이름은 민") == ("explicit", "active")  # asked for: saved at once
    # Turned off again, what waits still waits and can still be confirmed.
    client.put(url, json={"ask_first": False})
    [waiting] = client.get(f"{API}/today").json()["pending_memories"]
    assert waiting["content"] == "아침형 인간"
    # Without a space they are used everywhere: listed as such, to correct, stop or delete.
    everywhere = {"scope": "main", "status": "all"}
    listed = {m["content"]: m for m in client.get(f"{API}/memories", params=everywhere).json()}
    assert set(listed) == {"차를 좋아한다", "아침형 인간", "이름은 민"}
    tea = f"{API}/memories/{listed['차를 좋아한다']['id']}"
    fixed = client.patch(tea, json={"content": "커피를 좋아한다"}).json()
    assert (fixed["scope"], fixed["status"]) == ("main", "active")
    stopped = client.patch(f"{API}/memories/{fixed['id']}", json={"status": "retracted"})
    assert stopped.json()["status"] == "retracted"
    assert client.delete(f"{API}/memories/{fixed['id']}").status_code == 204


def test_an_inferred_memory_keeps_its_source_and_waits_for_confirmation(
    app_client: tuple[Any, TestClient],
) -> None:
    app, client = app_client
    client.put(f"{API}/memories/settings", json={"ask_first": True})
    secret = space(client, "secret", private=True)
    provider(client, "ollama", "qwen3")
    set_router(client, adapter="rule")
    app.state.llm_factory = Factory(
        FakeLLM(call("remember", {"content": "아침형 인간", "inferred": True}), answer("네"))
    )
    posted = post(client, secret["id"], "나 보통 6시에 일어나").json()
    assert wait_run(client, posted["run"]["id"])["status"] == "done"

    # Not in use yet: not listed as active, not recalled, not in Today's memories.
    assert client.get(f"{API}/memories").json() == []
    _, recalled = tool(client, "recall", {})
    assert recalled == []
    pending = client.get(f"{API}/memories", params={"status": "pending"}).json()
    assert len(pending) == 1
    memory = pending[0]
    assert (memory["origin"], memory["status"], memory["scope"]) == ("inferred", "pending", "main")
    assert memory["source_message_id"] == posted["message"]["id"]
    assert memory["source_space_id"] == secret["id"]
    assert memory["source"]["snippet"] == "나 보통 6시에 일어나"
    assert memory["source"]["space_name"] == "secret"
    # Listed in the space it was said in, and offered on Today for 확인.
    in_space = client.get(f"{API}/memories", params={"space_id": secret["id"], "status": "all"})
    assert [m["id"] for m in in_space.json()] == [memory["id"]]
    today = client.get(f"{API}/today").json()
    assert today["memories"] == [] and [m["id"] for m in today["pending_memories"]] == [
        memory["id"]
    ]

    confirmed = client.patch(f"{API}/memories/{memory['id']}", json={"status": "active"})
    assert confirmed.status_code == 200 and confirmed.json()["status"] == "active"
    assert [m["content"] for m in client.get(f"{API}/today").json()["memories"]] == ["아침형 인간"]

    async def local_recall() -> list[str]:
        ctx = ToolContext(app.state.sessionmaker, app.state.hub, "agent:t", secret["id"])
        return [m["content"] for m in await recall(ctx, RecallArgs())]

    assert portal(client).call(local_recall) == ["아침형 인간"]
    # A main memory said in a private space never reaches a cloud model or MCP...
    _, recalled = tool(client, "recall", {})
    assert recalled == []
    # ...until that space is no longer private.
    client.patch(f"{API}/spaces/{secret['id']}", json={"private": False})
    _, recalled = tool(client, "recall", {})
    assert [m["content"] for m in recalled] == ["아침형 인간"]
    assert recalled[0]["source_message_id"] == posted["message"]["id"]
    assert recalled[0]["origin"] == "inferred"


def test_correction_retraction_and_expiry_take_a_memory_out_of_use(
    app_client: tuple[Any, TestClient],
) -> None:
    _, client = app_client
    first = client.post(f"{API}/memories", json={"content": "커피는 라떼"}).json()
    assert (first["origin"], first["status"], first["source"]) == ("explicit", "active", None)

    corrected = client.patch(f"{API}/memories/{first['id']}", json={"content": "커피는 디카페인"})
    assert corrected.status_code == 200, corrected.text
    second = corrected.json()
    assert second["id"] != first["id"] and second["status"] == "active"
    _, recalled = tool(client, "recall", {"query": "커피"})
    assert [m["content"] for m in recalled] == ["커피는 디카페인"]
    every = {m["id"]: m for m in client.get(f"{API}/memories", params={"status": "all"}).json()}
    assert every[first["id"]]["superseded_by_id"] == second["id"]
    again = client.patch(f"{API}/memories/{first['id']}", json={"status": "retracted"})
    assert again.status_code == 409 and again.json()["code"] == "memory_superseded"

    retracted = client.patch(f"{API}/memories/{second['id']}", json={"status": "retracted"})
    assert retracted.json()["status"] == "retracted"
    _, recalled = tool(client, "recall", {"query": "커피"})
    assert recalled == []
    hits = client.post(f"{API}/command", json={"text": "커피"}).json()["hits"]
    assert not [h for h in hits if h["kind"] == "memory"]
    listed = client.get(f"{API}/memories", params={"status": "retracted"}).json()
    assert [m["id"] for m in listed] == [second["id"]]
    log = client.get(f"{API}/events-log", params={"object_type": "memory"}).json()
    assert {e["object_id"] for e in log} >= {first["id"], second["id"]}  # the audit trail stays

    term = client.post(f"{API}/memories", json={"content": "이번 학기 월수 9시 수업"}).json()
    past = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
    client.patch(f"{API}/memories/{term['id']}", json={"expires_at": past})
    _, recalled = tool(client, "recall", {"query": "학기"})
    assert recalled == [] and client.get(f"{API}/today").json()["memories"] == []
    client.patch(f"{API}/memories/{term['id']}", json={"expires_at": None})
    _, recalled = tool(client, "recall", {"query": "학기"})
    assert [m["id"] for m in recalled] == [term["id"]] and recalled[0]["expires_at"] is None

    later = (datetime.now(UTC) + timedelta(days=90)).isoformat()
    _, saved = tool(client, "remember", {"content": "기말 준비 중", "expires_at": later})
    assert saved["expires_at"] is not None and saved["source_message_id"] is None
    failed, error = tool(client, "remember", {"content": "x", "expires_at": past})
    assert failed and "past" in error


# Delegated tasks and decision cards ------------------------------------------------------


def _decision_turn(app: Any, client: TestClient, space_id: str, task_id: str, *after: Any) -> Any:
    """A turn that works on the task, draws a draft, files a decision on it and ends."""
    llm = FakeLLM(
        call("update_task", {"task_id": task_id, "status": "in_progress"}),
        call("create_task", {"title": "참고 자료 모으기"}),
        call("render_artifact", {"title": "초안", "kind": "html", "code": "<p>초안</p>"}),
        call(
            "ask_decision",
            {
                "question": "보고서 형식을 어떻게 할까요?",
                "context": "교수님 공지에 형식 지정이 없어요.",
                "options": ["A4 3쪽", "슬라이드 10장"],
                "recommended": 0,
                "task_id": task_id,
            },
        ),
        *after,
    )
    app.state.llm_factory = Factory(llm)
    posted = post(client, space_id, "보고서 초안 맡길게").json()
    return posted, wait_run(client, posted["run"]["id"]), llm


def test_a_decision_card_waits_on_the_user_and_its_answer_starts_one_follow_up(
    app_client: tuple[Any, TestClient],
) -> None:
    app, client = app_client
    work = space(client, "work")
    provider(client, "ollama", "qwen3")
    set_router(client, adapter="rule")
    task = client.post(f"{API}/tasks", json={"space_id": work["id"], "title": "보고서"}).json()
    assert task["waiting_on"] == "none" and task["run_id"] is None

    posted, run, llm = _decision_turn(app, client, work["id"], task["id"], answer("골라 주세요"))
    assert run["status"] == "done", run["error_text"]
    # The run did not wait on the card: it ended with its reply.
    assert "ask_decision" in {t.name for t in llm.tools[0]}
    draft = next(s for s in run["steps"] if s.get("tool_name") == "render_artifact")
    tasks: dict[str, dict[str, Any]] = {}
    for _ in range(100):  # settle_tasks runs just after the run is marked done
        tasks = {t["title"]: t for t in client.get(f"{API}/tasks").json()}
        if tasks["보고서"]["artifact_step_id"]:
            break
        time.sleep(0.01)
    linked = tasks["보고서"]
    assert (linked["waiting_on"], linked["run_id"]) == ("user", run["id"])
    assert linked["artifact_step_id"] == draft["id"]
    created = tasks["참고 자료 모으기"]
    assert created["source_message_id"] == posted["message"]["id"]
    assert created["run_id"] == run["id"] and created["waiting_on"] == "none"

    cards = client.get(f"{API}/today").json()["approvals"]
    assert len(cards) == 1
    card = cards[0]
    assert card["action"] == "decision" and card["task_title"] == "보고서"
    assert card["payload_json"]["options"] == ["A4 3쪽", "슬라이드 10장"]
    assert card["payload_json"]["space_id"] == work["id"]

    url = f"{API}/approvals/{card['id']}/resolve"
    wrong = client.post(url, json={"approve": True, "choice": "포스터"})
    assert wrong.status_code == 422 and wrong.json()["code"] == "decision_choice"
    assert client.post(url, json={"approve": True}).json()["code"] == "decision_choice"

    llm.turns.append(answer("A4 3쪽으로 쓸게요"))
    resolved = client.post(url, json={"approve": True, "choice": "A4 3쪽", "note": "표 포함"})
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["status"] == "approved"
    assert resolved.json()["payload_json"]["choice"] == "A4 3쪽"
    again = client.post(url, json={"approve": True, "choice": "슬라이드 10장"})
    assert again.status_code == 409 and again.json()["code"] == "approval_resolved"

    runs = client.get(f"{API}/runs", params={"space_id": work["id"]}).json()
    follow = [r for r in runs if r["id"] != run["id"]]
    assert len(follow) == 1  # one follow-up turn, not two
    assert wait_run(client, follow[0]["id"])["status"] == "done"
    messages = client.get(f"{API}/spaces/{work['id']}/messages").json()
    decisions = [m for m in messages if m["body"].startswith("[결정]")]
    assert [m["body"] for m in decisions] == [
        "[결정] 보고서 형식을 어떻게 할까요?\n선택: A4 3쪽\n메모: 표 포함"
    ]
    # The follow-up read the draft's conversation and the choice; the earlier tool
    # calls were not run again.
    assert llm.turns == []
    final = next(t for t in client.get(f"{API}/tasks").json() if t["id"] == task["id"])
    assert (final["waiting_on"], final["run_id"]) == ("none", follow[0]["id"])
    assert client.get(f"{API}/today").json()["approvals"] == []


def test_a_decision_outlives_its_run_and_a_restart(app_client: tuple[Any, TestClient]) -> None:
    app, client = app_client
    work = space(client, "work")
    provider(client, "ollama", "qwen3")
    set_router(client, adapter="rule")
    task = client.post(f"{API}/tasks", json={"space_id": work["id"], "title": "보고서"}).json()
    # The run fails after asking (the fake has no more turns): the card stays.
    _, run, llm = _decision_turn(app, client, work["id"], task["id"])
    assert run["status"] == "error"
    pending = client.get(f"{API}/approvals", params={"status": "pending"}).json()
    assert [a["action"] for a in pending] == ["decision"]
    other = client.post(f"{API}/tasks", json={"space_id": work["id"], "title": "x"}).json()
    client.patch(f"{API}/tasks/{other['id']}", json={"waiting_on": "bot"})

    portal(client).call(app.state.runner.recover)  # what a restart does
    pending = client.get(f"{API}/approvals", params={"status": "pending"}).json()
    assert [a["action"] for a in pending] == ["decision"]
    tasks = {t["id"]: t["waiting_on"] for t in client.get(f"{API}/tasks").json()}
    assert tasks[task["id"]] == "user" and tasks[other["id"]] == "none"

    llm.turns.append(answer("슬라이드로 갈게요"))
    url = f"{API}/approvals/{pending[0]['id']}/resolve"
    assert client.post(url, json={"approve": True, "choice": "슬라이드 10장"}).status_code == 200
    runs = client.get(f"{API}/runs", params={"space_id": work["id"]}).json()
    assert len(runs) == 2 and wait_run(client, runs[0]["id"])["status"] == "done"

    # Without a model the choice is still posted, and nothing waits any more.
    _decision_turn(app, client, work["id"], task["id"], answer("골라 주세요"))
    card = client.get(f"{API}/approvals", params={"status": "pending"}).json()[0]
    for p in client.get(f"{API}/providers").json():
        off = client.patch(f"{API}/providers/{p['id']}", json={"enabled": False})
        assert off.status_code == 200, off.text
    before = len(client.get(f"{API}/runs", params={"space_id": work["id"]}).json())
    url = f"{API}/approvals/{card['id']}/resolve"
    assert client.post(url, json={"approve": True, "note": "둘 다 말고 포스터"}).status_code == 200
    assert len(client.get(f"{API}/runs", params={"space_id": work["id"]}).json()) == before
    bodies = [m["body"] for m in client.get(f"{API}/spaces/{work['id']}/messages").json()]
    assert "[결정] 보고서 형식을 어떻게 할까요?\n메모: 둘 다 말고 포스터" in bodies
    final = next(t for t in client.get(f"{API}/tasks").json() if t["id"] == task["id"])
    assert final["waiting_on"] == "none"


# Weekly review and follow-ups ------------------------------------------------------------


def _age(app: Any, client: TestClient, model: Any, row_id: str, **values: Any) -> None:
    """Sets columns directly (an old done task, an old memory)."""
    from sqlalchemy import update

    async def run() -> None:
        async with app.state.sessionmaker() as session:
            await session.execute(update(model).where(model.id == row_id).values(**values))
            await session.commit()

    portal(client).call(run)


@pytest.mark.unknown_sources
def test_weekly_review_reads_the_last_seven_days(app_client: tuple[Any, TestClient]) -> None:
    from argos.models import Approval, Memory, Task

    app, client = app_client
    work = space(client, "work")
    other = space(client, "other")
    now = datetime.now(UTC)

    def task(title: str, space_id: str, **extra: Any) -> dict[str, Any]:
        body = {"space_id": space_id, "title": title, **extra}
        return client.post(f"{API}/tasks", json=body).json()

    task("이번 주에 끝낸 일", work["id"], status="done")
    old = task("지난달에 끝낸 일", work["id"], status="done")
    _age(app, client, Task, old["id"], updated_at=now - timedelta(days=30))
    task("다른 영역 끝낸 일", other["id"], status="done")
    task("마감 지난 일", work["id"], due_at=(now - timedelta(days=1)).isoformat())
    kept = client.post(f"{API}/memories", json={"content": "새 기억", "space_id": work["id"]})
    stale = client.post(f"{API}/memories", json={"content": "옛 기억", "space_id": work["id"]})
    _age(app, client, Memory, stale.json()["id"], updated_at=now - timedelta(days=9))

    async def approvals() -> None:
        async with app.state.sessionmaker() as session:
            for question, status in (("형식은?", "approved"), ("발표 순서는?", "pending")):
                payload = {"question": question, "options": ["a", "b"], "space_id": work["id"]}
                row = await services.create(
                    session,
                    app.state.hub,
                    Approval,
                    {"action": "decision", "payload_json": payload},
                    "agent:argos",
                )
                if status != "pending":
                    await services.resolve_approval(
                        session, app.state.hub, row.id, status, "user", {"choice": "a"}
                    )

    portal(client).call(approvals)

    week = client.get(f"{API}/review/weekly", params={"space_id": work["id"]}).json()
    assert [t["title"] for t in week["done_tasks"]] == ["이번 주에 끝낸 일"]
    assert [a["payload_json"]["choice"] for a in week["decisions"]] == ["a"]
    assert [m["id"] for m in week["memories"]] == [kept.json()["id"]]
    assert [a["payload_json"]["question"] for a in week["open_approvals"]] == ["발표 순서는?"]
    assert [t["title"] for t in week["overdue_tasks"]] == ["마감 지난 일"]
    everything = client.get(f"{API}/review/weekly").json()
    assert {t["title"] for t in everything["done_tasks"]} == {
        "이번 주에 끝낸 일",
        "다른 영역 끝낸 일",
    }


def test_weekly_summary_runs_only_on_a_local_model(app_client: tuple[Any, TestClient]) -> None:
    app, client = app_client
    url = f"{API}/review/weekly/summarize"
    assert client.post(url).json()["skipped"] == "empty"
    secret = space(client, "secret", private=True)
    client.post(
        f"{API}/tasks", json={"space_id": secret["id"], "title": "비밀 과제", "status": "done"}
    )
    llm = FakeLLM(answer("이번 주에는 비밀 과제를 끝냈어요."))
    app.state.llm_factory = Factory(llm)
    provider(client, "anthropic", "claude-opus-5-5", api_key="k")
    provider(client, "ollama", "gpt-oss:120b-cloud")  # runs on ollama.com
    out = client.post(url).json()
    assert out == {"summary": None, "skipped": "no_local_provider", "model": None}
    assert llm.calls == []  # nothing was sent to a cloud model

    provider(client, "ollama", "qwen3")
    out = client.post(url).json()
    assert out["summary"] == "이번 주에는 비밀 과제를 끝냈어요." and out["skipped"] is None
    assert "비밀 과제" in llm.calls[0][1].content  # a local model may read private spaces


def test_a_follow_up_is_asked_once_then_answered_snoozed_or_dismissed(
    app_client: tuple[Any, TestClient],
) -> None:
    app, client = app_client
    work = space(client, "work")
    provider(client, "ollama", "qwen3")
    set_router(client, adapter="rule")
    later = datetime.now(UTC) + timedelta(hours=2)
    llm = FakeLLM(
        call("schedule_follow_up", {"prompt": "발표는 어땠어?", "due_at": later.isoformat()}),
        call(
            "schedule_follow_up",
            {"prompt": "발표는 어땠어?", "due_at": later.isoformat()},
            "c2",
        ),
        answer("발표 끝나면 물어볼게요"),
    )
    app.state.llm_factory = Factory(llm)
    run = wait_run(client, post(client, work["id"], "내일 발표 있어").json()["run"]["id"])
    assert run["status"] == "done", run["error_text"]
    rows = client.get(f"{API}/follow-ups").json()
    assert [(f["prompt"], f["status"]) for f in rows] == [("발표는 어땠어?", "scheduled")]
    results = [s for s in run["steps"] if s["kind"] == "tool_result"]
    assert '"duplicate": true' in json.dumps(results[-1])  # the retry was kept once

    past = client.post(
        f"{API}/follow-ups",
        json={"space_id": work["id"], "prompt": "x", "due_at": "2020-01-01T00:00:00+00:00"},
    )
    assert past.status_code == 422 and past.json()["code"] == "follow_up_due"

    sent: list[tuple[str, str, str]] = []

    async def notify(title: str, body: str, url: str) -> None:
        sent.append((title, body, url))

    timer = app.state.follow_ups
    timer.notify = notify
    assert portal(client).call(timer.tick, datetime.now(UTC)) == 0  # not due yet
    assert portal(client).call(timer.tick, later + timedelta(minutes=1)) == 1
    assert portal(client).call(timer.tick, later + timedelta(minutes=2)) == 0  # never twice
    assert sent == [("후속 질문", "답할 후속 질문이 1개 있어요.", "/today")]
    asked = client.get(f"{API}/today").json()["follow_ups"]
    assert len(asked) == 1 and asked[0]["status"] == "asked"
    follow_id, thread = asked[0]["id"], asked[0]["asked_message_id"]
    assert [m["body"] for m in in_thread(client, work["id"], thread)] == [
        "후속 질문: 발표는 어땠어?"
    ]

    # 내일로 미루기: asked again a day later.
    snoozed = client.patch(f"{API}/follow-ups/{follow_id}", json={"status": "snoozed"}).json()
    assert snoozed["status"] == "snoozed"
    assert datetime.fromisoformat(snoozed["due_at"]) > datetime.now(UTC) + timedelta(hours=23)
    assert client.get(f"{API}/today").json()["follow_ups"] == []
    assert portal(client).call(timer.tick, later + timedelta(days=3)) == 1
    assert len(in_thread(client, work["id"], thread)) == 2  # in the same conversation

    url = f"{API}/follow-ups/{follow_id}"
    empty = client.patch(url, json={"status": "answered", "answer": " "})
    assert empty.status_code == 422 and empty.json()["code"] == "follow_up_answer"
    llm.turns.append(answer("잘했어요! 다음 할 일을 정리할게요"))
    answered = client.patch(url, json={"status": "answered", "answer": "잘 끝났어"})
    assert answered.status_code == 200 and answered.json()["status"] == "answered"
    again = client.patch(url, json={"status": "answered", "answer": "잘 끝났어"})
    assert again.status_code == 409 and again.json()["code"] == "follow_up_closed"
    runs = client.get(f"{API}/runs", params={"space_id": work["id"]}).json()
    assert len(runs) == 2 and wait_run(client, runs[0]["id"])["status"] == "done"
    bodies = [m["body"] for m in in_thread(client, work["id"], thread)]
    assert bodies.count("[후속 질문] 발표는 어땠어?\n답: 잘 끝났어") == 1
    assert bodies[-1] == "잘했어요! 다음 할 일을 정리할게요"

    # Answered before it is asked: a conversation of its own.
    early = client.post(
        f"{API}/follow-ups",
        json={"space_id": work["id"], "prompt": "시험은?", "due_at": later.isoformat()},
    ).json()
    llm.turns.append(answer("좋아요"))
    said = {"status": "answered", "answer": "아직"}
    early = client.patch(f"{API}/follow-ups/{early['id']}", json=said).json()
    run = client.get(f"{API}/runs", params={"space_id": work["id"]}).json()[0]
    wait_run(client, run["id"])
    said_there = in_thread(client, work["id"], early["asked_message_id"])
    assert [m["body"] for m in said_there] == ["[후속 질문] 시험은?\n답: 아직", "좋아요"]

    # 그만 받기: never asked.
    gone = client.post(
        f"{API}/follow-ups",
        json={"space_id": work["id"], "prompt": "과제는?", "due_at": later.isoformat()},
    ).json()
    client.patch(f"{API}/follow-ups/{gone['id']}", json={"status": "dismissed"})
    assert portal(client).call(timer.tick, later + timedelta(days=3)) == 0
    assert client.get(f"{API}/follow-ups").json() == []
    assert client.delete(f"{API}/follow-ups/{gone['id']}").status_code == 204


# Drafts (초안 나란히 검토) ---------------------------------------------------------------


def test_draft_paragraphs_keep_fenced_code_whole() -> None:
    text = "# 제목\n\n첫 문단\n이어짐\n\n```py\nx = 1\n\ny = 2\n```\n\n\n끝"
    assert drafts.paragraphs(text) == [
        "# 제목",
        "첫 문단\n이어짐",
        "```py\nx = 1\n\ny = 2\n```",
        "끝",
    ]
    assert drafts.paragraphs(drafts.join(drafts.paragraphs(text))) == drafts.paragraphs(text)


class ProposingLLM(FakeLLM):
    """Answers a 초안 수정 요청 with propose_draft_edit for the comment it names."""

    async def stream(self, messages: list[Msg], tools: list[ToolSpec]) -> AsyncIterator[Event]:
        if not self.turns:
            seen = " ".join(m.content for m in messages)
            draft_id, comment_id = re.findall(r"draft_id (\S+), comment_id (\S+?):", seen)[-1]
            args = {"draft_id": draft_id, "comment_id": comment_id, "text": "짧은 둘째 문단"}
            self.turns = [call("propose_draft_edit", args), answer("제안했어요")]
        async for event in super().stream(messages, tools):
            yield event


def test_a_comment_asks_chat_for_a_proposal_the_user_applies(
    app_client: tuple[Any, TestClient],
) -> None:
    app, client = app_client
    work = space(client, "work")
    provider(client, "ollama", "qwen3")
    set_router(client, adapter="rule")
    llm = ProposingLLM(answer("보고서 초안\n\n첫 문단입니다.\n\n둘째 문단이 너무 깁니다."))
    app.state.llm_factory = Factory(llm)
    run = wait_run(client, post(client, work["id"], "보고서 써 줘").json()["run"]["id"])
    assert run["status"] == "done", run["error_text"]
    reply = next(
        m
        for m in client.get(f"{API}/spaces/{work['id']}/messages").json()
        if m["role"] == "assistant"
    )

    # 초안 열기: the reply's text becomes the draft, and opening it again finds the same one.
    url = f"{API}/spaces/{work['id']}/drafts"
    body = {"title": "보고서 초안", "source_message_id": reply["id"]}
    opened = client.post(url, json=body)
    assert opened.status_code == 201
    draft = opened.json()
    assert draft["revision"] == 1 and draft["content"].startswith("보고서 초안")
    again = client.post(url, json=body)
    assert again.status_code == 200 and again.json()["id"] == draft["id"]
    assert [d["id"] for d in client.get(url).json()] == [draft["id"]]

    # Paragraph comment → a revision turn in the chat → propose_draft_edit stores a proposal.
    comment = client.post(
        f"{API}/drafts/{draft['id']}/comments",
        json={"revision": 1, "paragraph_index": 2, "body": "더 짧게"},
    )
    assert comment.status_code == 201
    comment_id = comment.json()["id"]
    assert comment.json()["quote"] == "둘째 문단이 너무 깁니다."
    runs = client.get(f"{API}/runs", params={"space_id": work["id"]}).json()
    assert wait_run(client, runs[0]["id"])["status"] == "done"
    detail = client.get(f"{API}/drafts/{draft['id']}").json()
    assert detail["revision"] == 1 and "너무 깁니다" in detail["content"]  # not applied yet
    assert detail["comments"][0]["proposed_text"] == "짧은 둘째 문단"
    bodies = [m["body"] for m in client.get(f"{API}/spaces/{work['id']}/messages").json()]
    assert any(b.startswith("[초안 수정 요청] 보고서 초안 · 문단 3") for b in bodies)

    # 적용 on a stale revision is refused; on the current one it replaces the paragraph.
    apply = f"{API}/drafts/{draft['id']}/comments/{comment_id}"
    stale = client.patch(apply, json={"status": "applied", "expected_revision": 0})
    assert stale.status_code == 409 and stale.json()["code"] == "draft_conflict"
    applied = client.patch(apply, json={"status": "applied", "expected_revision": 1}).json()
    assert applied["revision"] == 2
    assert drafts.paragraphs(applied["content"])[2] == "짧은 둘째 문단"
    assert applied["comments"][0]["status"] == "applied"
    twice = client.patch(apply, json={"status": "applied", "expected_revision": 2})
    assert twice.status_code == 409 and twice.json()["code"] == "comment_closed"


def test_draft_edits_need_the_current_revision(app_client: tuple[Any, TestClient]) -> None:
    _, client = app_client
    work = space(client, "work")
    url = f"{API}/spaces/{work['id']}/drafts"
    draft = client.post(url, json={"title": "메일", "content": "안녕하세요\n\n본문"}).json()
    edit = f"{API}/drafts/{draft['id']}"
    saved = client.patch(edit, json={"expected_revision": 1, "content": "안녕하세요\n\n새 본문"})
    assert saved.status_code == 200 and saved.json()["revision"] == 2
    stale = client.patch(edit, json={"expected_revision": 1, "content": "덮어쓰기"})
    assert stale.status_code == 409 and stale.json()["code"] == "draft_conflict"
    assert client.get(edit).json()["content"] == "안녕하세요\n\n새 본문"

    comments = f"{edit}/comments"
    old = client.post(comments, json={"revision": 1, "paragraph_index": 0, "body": "x"})
    assert old.status_code == 409 and old.json()["code"] == "draft_conflict"
    missing = client.post(comments, json={"revision": 2, "paragraph_index": 5, "body": "x"})
    assert missing.status_code == 422 and missing.json()["code"] == "draft_paragraph"

    # A proposal on a paragraph that was since rewritten is refused, never misapplied.
    row = client.post(
        comments,
        json={"revision": 2, "paragraph_index": 1, "body": "x", "request_revision": False},
    ).json()
    client.patch(edit, json={"expected_revision": 2, "content": "안녕하세요\n\n전혀 다른 글"})
    moved = client.patch(
        f"{comments}/{row['id']}",
        json={"status": "applied", "expected_revision": 3, "text": "대체"},
    )
    assert moved.status_code == 409 and moved.json()["code"] == "draft_conflict"
    dismissed = client.patch(f"{comments}/{row['id']}", json={"status": "dismissed"}).json()
    assert dismissed["revision"] == 3 and dismissed["comments"][0]["status"] == "dismissed"
    assert client.get(f"{API}/runs", params={"space_id": work["id"]}).json() == []


def test_draft_tools_create_and_only_propose(app_client: tuple[Any, TestClient]) -> None:
    app, client = app_client
    work = space(client, "work")
    ctx = ToolContext(app.state.sessionmaker, app.state.hub, "agent:argos", work["id"])
    created = portal(client).call(
        tools.create_draft, ctx, tools.CreateDraftArgs(title="계획", content="하나\n\n둘")
    )
    proposal = tools.ProposeDraftEditArgs(
        draft_id=created["id"], paragraph_index=1, text="둘(수정)", note="명확하게"
    )
    result = portal(client).call(tools.propose_draft_edit, ctx, proposal)
    assert result["applied"] is False
    detail = client.get(f"{API}/drafts/{created['id']}").json()
    assert detail["content"] == "하나\n\n둘" and detail["revision"] == 1
    assert [(c["quote"], c["proposed_text"]) for c in detail["comments"]] == [("둘", "둘(수정)")]
    names = set(tools.core_tools().tools)
    assert {"create_draft", "propose_draft_edit"} <= names


def test_a_draft_is_handed_to_another_bot_for_one_review_turn(
    app_client: tuple[Any, TestClient],
) -> None:
    app, client = app_client
    work = space(client, "work")
    local = provider(client, "ollama", "qwen3")
    set_router(client, adapter="rule")
    reviewer = client.post(
        f"{API}/bots",
        json={"name": "reviewer", "display_name": "검토 봇", "provider_id": local["id"]},
    ).json()
    task = client.post(f"{API}/tasks", json={"space_id": work["id"], "title": "보고서"}).json()
    draft = client.post(
        f"{API}/spaces/{work['id']}/drafts",
        json={"title": "보고서", "content": "주장\n\n근거 없음", "task_id": task["id"]},
    ).json()
    proposal = {"draft_id": draft["id"], "paragraph_index": 1, "text": "근거: 2주 측정"}
    llm = FakeLLM(
        call("propose_draft_edit", {**proposal, "note": "근거 보강"}), answer("검토했어요")
    )
    app.state.llm_factory = Factory(llm)

    url = f"{API}/drafts/{draft['id']}/handoff"
    posted = client.post(url, json={"bot_id": reviewer["id"], "instruction": "근거만 봐 줘"})
    assert posted.status_code == 201, posted.text
    body = posted.json()["message"]["body"]
    assert body.startswith("[검토 요청 → @reviewer] 보고서 · 1판\n요청: 근거만 봐 줘")
    assert "[paragraph_index 1]\n근거 없음" in body
    run = wait_run(client, posted.json()["run"]["id"])
    assert run["status"] == "done" and run["bot_id"] == reviewer["id"]

    detail = client.get(f"{API}/drafts/{draft['id']}").json()
    assert detail["content"] == "주장\n\n근거 없음" and detail["revision"] == 1  # only proposed
    assert [(c["paragraph_index"], c["proposed_text"]) for c in detail["comments"]] == [
        (1, "근거: 2주 측정")
    ]
    linked: dict[str, Any] = {}
    for _ in range(100):  # settle_tasks runs just after the run is marked done
        linked = next(t for t in client.get(f"{API}/tasks").json() if t["id"] == task["id"])
        if linked["waiting_on"] == "none":
            break
        time.sleep(0.01)
    assert linked["run_id"] == run["id"] and linked["waiting_on"] == "none"  # turn ended


def test_a_handoff_is_checked_before_it_starts(app_client: tuple[Any, TestClient]) -> None:
    _, client = app_client
    secret = space(client, "secret", private=True)
    provider(client, "ollama", "qwen3")
    cloud = provider(client, "anthropic", "claude-opus-5-5", api_key="sk-x")
    set_router(client, adapter="rule")
    remote = client.post(
        f"{API}/bots",
        json={"name": "remote", "display_name": "클라우드 봇", "provider_id": cloud["id"]},
    ).json()
    draft = client.post(
        f"{API}/spaces/{secret['id']}/drafts", json={"title": "비밀", "content": "내용"}
    ).json()
    url = f"{API}/drafts/{draft['id']}/handoff"

    refused = client.post(url, json={"bot_id": remote["id"], "instruction": "검토"})
    assert refused.status_code == 403 and refused.json()["code"] == "handoff_private_cloud"
    missing = client.post(url, json={"bot_id": "nope", "instruction": "검토"})
    assert missing.status_code == 404
    client.patch(f"{API}/providers/{cloud['id']}", json={"enabled": False})
    off = client.post(url, json={"bot_id": remote["id"], "instruction": "검토"})
    assert off.status_code == 422 and off.json()["code"] == "handoff_bot_unavailable"
    gone = client.post(
        f"{API}/drafts/nope/handoff", json={"bot_id": remote["id"], "instruction": "x"}
    )
    assert gone.status_code == 404
    # Nothing was posted or started.
    assert client.get(f"{API}/spaces/{secret['id']}/messages").json() == []
    assert client.get(f"{API}/runs", params={"space_id": secret["id"]}).json() == []
