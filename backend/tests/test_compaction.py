"""The history a model gets: a token budget, one stored summary of what does not fit."""

import json
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import httpx2
import pytest
from fakes import Factory, FakeLLM, answer, call
from fastapi.testclient import TestClient
from openai import AsyncOpenAI
from test_agents import API, post, provider, set_router, space, wait_run

from argos import compaction, context_window
from argos.config import Settings
from argos.context_window import CUT, NOTE, STUB, STUB_DONE, Room, bound, mlx_prompt, size, tokens
from argos.main import create_app
from argos.models import ModelProvider
from argos.providers import LocalityProbe
from argos.runtime import Completion, Event, Msg, OpenAIChatLLM, RepeatedError, ToolCall, ToolSpec

LONG = "가나다 " * 120  # about 430 tokens


class Writer:
    """Answers chat turns with a long reply and summary requests with `summary`."""

    def __init__(self, summary: str | Exception = "요약: 발표는 금요일") -> None:
        self.summary = summary
        self.chats: list[list[Msg]] = []
        self.asked: list[str] = []

    async def stream(self, messages: list[Msg], tools: list[ToolSpec]) -> AsyncIterator[Event]:
        if (
            "writes the summary" in messages[0].content
            or "write the summary" in messages[0].content
        ):
            assert tools == []
            self.asked.append(messages[1].content)
            if isinstance(self.summary, Exception):
                raise self.summary
            line = self.summary and f"{self.summary} {len(self.asked)}"
            yield answer(f"{line}\n{line}")  # repeated, as a small model may: kept once
            return
        self.chats.append([Msg(m.role, m.content) for m in messages])
        yield answer(f"답 {len(self.chats)} {LONG}")


@pytest.fixture
def small(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[Any, TestClient]]:
    async def room(*_: Any) -> Room:
        return Room(prompt=20_000, history=3_000)

    monkeypatch.setattr(context_window, "room", room)
    app = create_app(settings)
    with TestClient(app) as client:
        yield app, client


def say(client: TestClient, target: str, body: str, **extra: Any) -> dict[str, Any]:
    run = post(client, target, body, **extra).json()["run"]
    return wait_run(client, run["id"])


def rows(app: Any) -> list[tuple[str, int, str]]:
    import sqlite3

    with sqlite3.connect(app.state.settings.db_file) as db:
        return db.execute("SELECT id, count, body FROM context_summary ORDER BY id").fetchall()


def test_overflow_is_summarised_once_and_the_summary_is_extended(
    small: tuple[Any, TestClient],
) -> None:
    app, client = small
    provider(client, "ollama", "qwen3")
    set_router(client, adapter="rule")
    target = space(client, "work")["id"]
    llm = Writer()
    app.state.llm_factory = Factory(llm)
    for i in range(20):
        assert say(client, target, f"질문 {i} {LONG}")["status"] == "done"
        if not llm.asked:
            # Everything word for word while it fits.
            assert len(llm.chats[-1]) == 2 * i + 2
    assert 2 <= len(llm.asked) <= 6, len(llm.asked)  # not at every turn
    assert "질문 0" in llm.asked[0]
    # The next one reads only what is new, and is added below.
    assert "질문 0 " not in llm.asked[1] and "질문 " in llm.asked[1]
    last = llm.chats[-1]
    assert last[1].role == "user" and last[1].content.startswith(compaction.HEAD)
    assert (
        "요약: 발표는 금요일 1\n요약: 발표는 금요일 2" in last[1].content
        and "질문 19" in last[-1].content
    )
    assert sum(map(size, last[1:])) <= 3_200
    # Between two summaries the start of the prompt does not change.
    heads = [chat[1].content for chat in llm.chats[-2:]]
    assert heads[0] == heads[1] or len(llm.chats[-1]) < len(llm.chats[-2])
    [(key, count, body)] = rows(app)
    assert key == f"{target}:local" and count % 2 == 0 and body.count("요약") == len(llm.asked)
    # The conversation on screen is untouched, and the summary is not in the event log.
    assert len(client.get(f"{API}/spaces/{target}/messages?limit=100").json()) == 40
    assert "context_summary" not in client.get(f"{API}/activity?limit=200").text
    assert client.delete(f"{API}/spaces/{target}").status_code in (204, 409)


def test_the_summary_reads_old_answers_without_raw_calls_and_says_it_is_working(
    small: tuple[Any, TestClient],
) -> None:
    import sqlite3

    app, client = small
    provider(client, "ollama", "qwen3")
    set_router(client, adapter="rule")
    target = space(client, "work")["id"]
    llm = Writer()
    app.state.llm_factory = Factory(llm)
    say(client, target, f"질문 0 {LONG}")
    raw = '<tool_call>{"name": "create_task", "arguments": {"title": "A"}}</tool_call>'
    with sqlite3.connect(app.state.settings.db_file) as db:
        db.execute("UPDATE message SET body = ? WHERE role = 'assistant'", (f"네.\n{raw}",))
    states: list[str] = []
    publish = app.state.hub.publish

    def watch(event: dict[str, Any]) -> None:
        if event["type"] == "agent.state":
            states.append(event["state"])
        publish(event)

    app.state.hub.publish = watch
    for i in range(1, 8):
        states.clear()
        say(client, target, f"질문 {i} {LONG}")
        if llm.asked:
            break
        assert "summarizing" not in states
    assert states[:2] == ["summarizing", "preparing"]
    assert "tool_call" not in llm.asked[0] and "실행되지 않았어요" in llm.asked[0]
    assert "tool_call" not in "".join(m.content for chat in llm.chats for m in chat)
    say(client, target, "이어서")  # its row still has the raw call: the summary holds
    assert len(rows(app)) == 1 and len(llm.asked) == 1


def test_a_summary_that_got_stuck_is_kept_with_the_loop_once(
    small: tuple[Any, TestClient],
) -> None:
    app, client = small
    provider(client, "ollama", "qwen3")
    set_router(client, adapter="rule")
    target = space(client, "work")["id"]
    app.state.llm_factory = Factory(Writer(RepeatedError("- 발표는 금요일", 900)))
    for i in range(6):
        assert say(client, target, f"질문 {i} {LONG}")["status"] == "done"
    assert [body for *_, body in rows(app)] == ["- 발표는 금요일"]


@pytest.mark.parametrize("broken", [RuntimeError("down"), ""])
def test_a_failed_summary_drops_the_oldest_and_says_so(
    small: tuple[Any, TestClient], broken: str | Exception
) -> None:
    app, client = small
    provider(client, "ollama", "qwen3")
    set_router(client, adapter="rule")
    target = space(client, "work")["id"]
    llm = Writer(broken)
    app.state.llm_factory = Factory(llm)
    for i in range(6):
        assert say(client, target, f"질문 {i} {LONG}")["status"] == "done"
    last = llm.chats[-1]
    assert "older message(s) of this conversation are not included" in last[1].content
    assert "질문 5" in last[-1].content and rows(app) == []


def test_a_cloud_model_neither_summarises_nor_gets_what_is_private(
    small: tuple[Any, TestClient],
) -> None:
    app, client = small
    provider(client, "ollama", "qwen3")
    cloud = provider(client, "anthropic", "claude-opus-5-5", api_key="k")
    set_router(client, adapter="rule")
    target = space(client, "work")["id"]
    local, remote = Writer("비밀 요약: 카드 번호 1234"), Writer("공개 요약")
    app.state.llm_factory = Factory(qwen3=local, claude_opus_5_5=remote)
    say(client, target, f"내 카드 번호는 1234-5678이야 {LONG}")
    for i in range(6):  # by the local model, which is told of it; and without it by the other
        say(client, target, f"비밀 질문 {i} {LONG}")
    for i in range(6):
        say(client, target, f"질문 {i} {LONG}", provider_id=cloud["id"])
    assert local.asked and "1234-5678" in local.asked[0]
    assert say(client, target, "이어서", provider_id=cloud["id"])["status"] == "done"
    assert remote.asked and "공개 요약" in remote.chats[-1][1].content
    seen = "\n".join([*remote.asked, *(m.content for c in remote.chats for m in c)])
    assert "1234" not in seen and "비밀" not in seen
    assert [r[0] for r in rows(app)] == [f"{target}:cloud", f"{target}:local"]
    runs = client.get(f"{API}/runs").json()  # the summary call is metered too
    assert 20 in {r["input_tokens"] for r in runs if r["provider_id"] == cloud["id"]}


def test_a_changed_message_voids_the_summary(small: tuple[Any, TestClient]) -> None:
    import sqlite3

    app, client = small
    provider(client, "ollama", "qwen3")
    set_router(client, adapter="rule")
    target = space(client, "work")["id"]
    llm = Writer()
    app.state.llm_factory = Factory(llm)
    for i in range(6):
        say(client, target, f"질문 {i} {LONG}")
    assert rows(app)
    with sqlite3.connect(app.state.settings.db_file) as db:
        db.execute("UPDATE message SET body = '지움' WHERE body LIKE '질문 0%'")
        db.execute("UPDATE message SET body = '짧게' WHERE body LIKE '답%'")
    before = len(llm.asked)
    say(client, target, "그래서?")
    assert len(llm.asked) == before and rows(app) == []  # now everything fits again
    assert "요약" not in "".join(m.content for m in llm.chats[-1])


def test_a_tool_loop_stays_within_the_room() -> None:
    def results(n: int, text: str) -> list[Msg]:
        out = [Msg("system", "s"), Msg("user", "q")]
        for i in range(n):
            out += [
                Msg("assistant", "", [ToolCall(f"c{i}", "read", {})]),
                Msg("tool", f"{i} {text}", tool_call_id=f"c{i}", images=["x"]),
            ]
        return out

    short = results(2, "ok")
    assert bound(short, 10_000, {"read"}) == []
    assert short == results(2, "ok")
    page = "x" * 6_000  # 2,000 tokens, and a picture
    messages = results(6, page)
    gone = bound(messages, 10_000, {"read"})
    assert sum(map(size, messages)) <= 7_500
    assert messages[3].content == STUB and messages[3].images == []
    assert messages[-1].content == f"5 {page}"  # the newest is whole
    # Told which calls it may make again; a write is never one of them.
    assert [c.id for c in gone] == ["c0", "c1", "c2", "c3"]
    writes = results(6, page)
    assert bound(writes, 10_000, set()) == [] and writes[3].content == STUB_DONE
    failed = results(6, page)
    failed[3].content = '{"error": "x"}' + " " * 6_000
    bound(failed, 10_000, {"read"})
    assert failed[3].content.startswith('{"error"')  # why it failed stays
    noted = results(1, "가" * 20_000)
    noted[-1].content += f"{NOTE}you did this before]"
    bound(noted, 5_000, {"read"})
    assert noted[-1].content.endswith(f"{CUT}{NOTE}you did this before]")
    huge = results(1, "가" * 20_000)
    bound(huge, 5_000, {"read"})
    assert huge[-1].content.endswith(CUT) and sum(map(size, huge)) <= 5_000
    assert "�" not in huge[-1].content


def test_mlx_room_follows_the_memory_and_the_model(tmp_path: Path) -> None:
    gb = 1024**3
    assert mlx_prompt("/nowhere", 8192, 16 * gb) == 12_288

    def config(**extra: Any) -> str:
        base = {"num_attention_heads": 16, "hidden_size": 4096, "num_hidden_layers": 32}
        (tmp_path / "config.json").write_text(json.dumps({"text_config": {**base, **extra}}))
        return str(tmp_path)

    hybrid = config(
        num_key_value_heads=4, layer_types=(["linear_attention"] * 3 + ["full_attention"]) * 8
    )
    assert mlx_prompt(hybrid, 8192, 16 * gb) == 32_768
    (tmp_path / "experts.bin").touch()  # its engine keeps one copy, in 8 bits
    assert mlx_prompt(hybrid, 8192, 16 * gb) == 32_000
    assert mlx_prompt(hybrid, 8192, 16 * gb, 64_000) == 64_000
    (tmp_path / "experts.bin").unlink()
    assert mlx_prompt(config(), 8192, 16 * gb) == 12_288  # every layer grows
    assert mlx_prompt(config(max_position_embeddings=16_384), 8192, 64 * gb) == 8_192


async def test_where_the_window_comes_from(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(context_window, "_seen", {})
    state: dict[str, Any] = {"ps": [], "show": ""}

    def serve(request: httpx2.Request) -> httpx2.Response:
        path = request.url.path
        if path == "/api/ps":
            return httpx2.Response(200, json={"models": state["ps"]})
        if path == "/api/show":
            return httpx2.Response(200, json={"parameters": state["show"]})
        if path == "/v1/models":
            row = {"id": "m", "object": "model", "created": 0, "owned_by": "x"}
            return httpx2.Response(200, json={"data": [{**row, "max_model_len": 40_000}]})
        return httpx2.Response(404)

    transport = httpx2.MockTransport(serve)
    probe = LocalityProbe(transport=transport)

    async def prompt(kind: str, model: str = "m", llm: Any = None, **extra: Any) -> int:
        row = ModelProvider(kind=kind, model_id=model, **extra)
        return (await context_window.room(row, model, llm, probe, 5_000)).prompt

    assert await prompt("anthropic") == await prompt("codex") == await prompt("openai") == 84_000
    assert await prompt("ollama") == 32_768 * 3 // 4  # not in its list of local models: cloud
    state["show"] = 'num_ctx                        8192\nstop    "x"'
    assert await prompt("ollama") == 8192 * 3 // 4
    state["ps"] = [{"name": "m:latest", "context_length": 65_536}]
    assert await prompt("ollama") == 65_536 - 16_000
    state["ps"], state["show"] = [], ""  # unloaded: what it ran with last time
    assert await prompt("ollama") == 65_536 - 16_000
    own = {"context_tokens": 20_000, "max_tokens": 1_000}
    assert await prompt("ollama", config_json=own) == 19_000
    http = httpx2.AsyncClient(transport=transport)
    base = "http://127.0.0.1:9000/v1"
    client = AsyncOpenAI(api_key="k", base_url=base, http_client=http)  # pyright: ignore[reportArgumentType]
    llm = OpenAIChatLLM(client, "m")
    assert await prompt("openai", llm=llm, base_url=base) == 30_000
    assert await prompt("openai", "other", llm=llm, base_url=base) == 16_384 * 3 // 4
    room = await context_window.room(
        ModelProvider(kind="ollama", config_json={"context_tokens": 4096}), "m", llm, probe, 5_000
    )
    assert room.history == context_window.MIN_HISTORY


def test_a_long_turn_forgets_its_oldest_results(small: tuple[Any, TestClient]) -> None:
    app, client = small
    provider(client, "ollama", "qwen3")
    set_router(client, adapter="rule")
    target = space(client, "work")["id"]
    notes = "가" * 4_000
    big = [call("create_task", {"title": f"할 일 {i}", "notes": notes}) for i in range(8)]
    llm = FakeLLM(*big, answer("끝"))
    app.state.llm_factory = Factory(llm)
    assert say(client, target, "추가해줘")["status"] == "done"
    assert any(m.content == STUB_DONE for m in llm.calls[-1])
    assert tokens("가") == 2


def test_each_conversation_has_its_own_summary_and_tool_record(
    small: tuple[Any, TestClient],
) -> None:
    app, client = small
    provider(client, "ollama", "qwen3")
    set_router(client, adapter="rule")
    target = space(client, "work")["id"]
    llm = Writer()
    app.state.llm_factory = Factory(llm)

    def start(body: str) -> str:
        posted = post(client, target, body, new_thread=True).json()
        wait_run(client, posted["run"]["id"])
        return posted["message"]["thread_id"]

    first = start(f"첫째 0 {LONG}")
    for i in range(1, 6):
        say(client, target, f"첫째 {i} {LONG}", thread_id=first)
    asked = len(llm.asked)
    assert asked and [r[0] for r in rows(app)] == [f"{first}:local"]
    app.state.llm_factory = Factory(
        tools := FakeLLM(call("create_task", {"title": "첫째 할 일"}), answer("했어요"))
    )
    say(client, target, "할 일 추가해줘", thread_id=first)
    assert "요약: " in str(tools.calls[0])
    app.state.llm_factory = Factory(llm)

    # A new conversation, and the one without a thread, start with nothing of the first.
    second = start("둘째 0")
    say(client, target, "기본 0")
    for chat in llm.chats[-2:]:
        assert len(chat) == 2 and "첫째" not in str(chat) and "요약" not in str(chat)
        assert "Record by Argos" not in str(chat)
    # The first goes on with its summary and is told of its own tool use.
    say(client, target, "이어서", thread_id=first)
    assert "요약: " in llm.chats[-1][1].content and "첫째 할 일" in llm.chats[-1][-1].content
    for i in range(6):
        say(client, target, f"둘째 {i} {LONG}", thread_id=second)
    assert {r[0] for r in rows(app)} == {f"{first}:local", f"{second}:local"}
    assert "첫째" not in "".join(llm.asked[asked:]).replace("첫째 할 일", "")


def test_the_long_conversation_of_an_automation_is_summarised(
    small: tuple[Any, TestClient],
) -> None:
    app, client = small
    provider(client, "ollama", "qwen3")
    set_router(client, adapter="rule")
    target = space(client, "work")["id"]
    llm = Writer()
    app.state.llm_factory = Factory(llm)
    body = {
        "name": "매일",
        "space_id": target,
        "prompt_template": f"정리 {LONG}",
        "trigger_kind": "cron",
        "cron_expr": "0 8 * * *",
    }
    rule = client.post(f"{API}/automations", json=body).json()["id"]
    for _ in range(8):
        fired = client.post(f"{API}/automations/{rule}/run").json()
        assert wait_run(client, fired["run_id"])["status"] == "done"
    [thread] = client.get(f"{API}/spaces/{target}/threads").json()
    [(key, _, _)] = rows(app)
    assert key == f"{thread['id']}:local" and llm.asked
    assert llm.chats[-1][1].content.startswith(compaction.HEAD)


@pytest.mark.parametrize(("window", "tools"), [(90_000, "all"), (4_096, "some"), (1_100, None)])
def test_a_request_that_cannot_fit_is_not_sent(
    settings: Settings, window: int, tools: str | None
) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        made = provider(client, "ollama", "qwen3", config_json={"context_tokens": window})
        assert made["config_json"]["context_tokens"] == window
        set_router(client, adapter="rule")
        target = space(client, "work")["id"]
        llm = FakeLLM(answer("네"), answer("네"))
        app.state.llm_factory = Factory(llm)
        run = say(client, target, "안녕")
        if tools is None:
            assert run["error_text"].startswith("context_too_small: 이 모델이") and not llm.calls
            return
        assert run["status"] == "done", run["error_text"]
        names = {t.name for t in llm.tools[0]}
        assert "create_task" in names and ("browser_open" in names) == (tools == "all")

        def sent(i: int) -> int:
            return context_window.spec_tokens(llm.tools[i]) + sum(map(size, llm.calls[i]))

        assert sent(0) <= window * 3 // 4
        # A message that is longer than the window on its own.
        run = say(client, target, "가" * window)
        assert run["error_text"].startswith("context_too_small")
        assert all(sum(map(size, sent)) <= window for sent in llm.calls)


def test_a_run_says_how_much_its_last_request_took(small: tuple[Any, TestClient]) -> None:
    app, client = small
    provider(client, "ollama", "qwen3")
    set_router(client, adapter="rule")
    target = space(client, "work")["id"]
    done = Completion("네", input_tokens=7_000, output_tokens=900)  # 898 of them reasoning
    llm = FakeLLM(call("list_spaces", {}), done)
    app.state.llm_factory = Factory(llm)
    run = say(client, target, "안녕")
    assert run["input_tokens"] == 7_010  # all steps
    assert (run["context_used"], run["context_room"]) == (7_000 + tokens("네"), 20_000)
    # What a summary read is not the conversation's request.
    writer = Writer()
    app.state.llm_factory = Factory(writer)
    while not writer.asked:
        run = say(client, target, f"질문 {LONG}")
    assert run["context_used"] == 10 + 5


def test_without_a_count_of_the_request_it_is_estimated() -> None:
    used = context_window.used
    assert used(Completion("네네"), 500) == 500 + tokens("네네")
    # Codex counts all requests of its turn together.
    assert used(Completion("네네", input_tokens=9_000, summed=True), 500) == 500 + tokens("네네")
