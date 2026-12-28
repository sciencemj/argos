import asyncio
import base64
import json
import re
import sys
import threading
import weakref
from collections.abc import AsyncIterator, Callable, Generator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import httpx2
import pytest
from anthropic import AsyncAnthropic
from openai import AsyncOpenAI

from argos import runtime as runtime_module
from argos.efforts import apply_effort
from argos.keychain import MemoryStore, provider_key
from argos.models import ModelProvider
from argos.prompt_memo import PromptMemo
from argos.providers import LocalityProbe, locality, make_llm_factory, price
from argos.runtime import (
    GREEDY,
    AnthropicLLM,
    ClaudeCodeAdapter,
    CodexAdapter,
    Completion,
    LLMError,
    MlxChatLLM,
    MlxLocalRuntime,
    Msg,
    OpenAIChatLLM,
    Reasoning,
    RepeatChoice,
    RepeatedError,
    Rewind,
    Sampling,
    State,
    TextDelta,
    ToolCall,
    ToolSpec,
    TurboMode,
    anthropic_messages,
    close_reasoning,
    complete,
    prefill,
    read_tool_calls,
    sampling_options,
)
from argos.supervisor import JobSupervisor

FIXTURES = Path(__file__).parent / "fixtures"
TOOL = ToolSpec("list_tasks", "List tasks", {"type": "object", "properties": {}})


async def collect(stream: AsyncIterator[Any]) -> tuple[str, Completion]:
    text, final = "", None
    async for event in stream:
        if isinstance(event, TextDelta):
            text += event.text
        else:
            final = event
    assert final is not None
    return text, final


def sse(*events: dict[str, Any], named: bool = False) -> bytes:
    lines: list[str] = []
    for event in events:
        if named:
            lines.append(f"event: {event['type']}")
        lines.append(f"data: {json.dumps(event)}\n")
    if not named:
        lines.append("data: [DONE]\n")
    return "\n".join(lines).encode()


# Locality and prices ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "url", "expected"),
    [
        ("mlx_local", None, "device"),
        ("ollama", None, "device"),
        ("ollama", "http://localhost:11434/v1", "device"),
        ("openai", "http://192.168.0.7:8000/v1", "lan"),
        ("openai", "http://100.101.1.2:8000/v1", "lan"),
        ("openai", "http://studio.local:1234/v1", "lan"),
        ("openai", "https://box.tailnet.ts.net/v1", "lan"),
        ("openai", None, "cloud"),
        ("openai", "https://api.together.xyz/v1", "cloud"),
        ("anthropic", "http://127.0.0.1:9000", "cloud"),
        ("claude_code", None, "cloud"),
        ("codex", None, "cloud"),
    ],
)
def test_locality(kind: str, url: str | None, expected: str) -> None:
    assert locality(kind, url) == expected


def test_price_uses_model_then_wildcard_and_local_is_free() -> None:
    prices = {"prices": {"big": {"input": 4, "output": 20}, "*": {"input": 1, "output": 2}}}
    cloud = ModelProvider(kind="openai", locality="cloud", config_json=prices)
    assert price(cloud, "big", 1_000_000, 500_000, "cloud") == pytest.approx(14.0)
    assert price(cloud, "other", 1_000_000, 1_000_000, "cloud") == pytest.approx(3.0)
    local = ModelProvider(kind="ollama", locality="device", config_json=prices)
    assert price(local, "big", 1_000_000, 1_000_000, "device") == 0.0


# Keys -----------------------------------------------------------------------------------


async def test_factory_never_reads_ambient_api_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "env-anthropic")
    monkeypatch.setenv("OPENAI_API_KEY", "env-openai")
    secrets = MemoryStore()
    factory = make_llm_factory(secrets, MlxLocalRuntime())
    claude = ModelProvider(id="a", kind="anthropic", model_id="m", locality="cloud")
    with pytest.raises(LLMError):
        await factory(claude, "m")  # no saved key: refused, the env key is ignored
    await secrets.set(provider_key("a"), "saved")
    built = await factory(claude, "m")
    assert isinstance(built, AnthropicLLM) and built.client.api_key == "saved"
    openai = ModelProvider(id="o", kind="openai", model_id="m", locality="cloud")
    built = await factory(openai, "m")
    assert isinstance(built, OpenAIChatLLM) and built.client.api_key == "unused"


# OpenAI-compatible ---------------------------------------------------------------------


def _chunk(delta: dict[str, Any] | None = None, usage: dict[str, int] | None = None):
    return {
        "id": "c1",
        "object": "chat.completion.chunk",
        "created": 1,
        "model": "m",
        "choices": [] if delta is None else [{"index": 0, "delta": delta, "finish_reason": None}],
        "usage": usage,
    }


async def test_openai_streams_text_tool_calls_and_usage() -> None:
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        body = sse(
            _chunk({"role": "assistant", "content": "Hel"}),
            _chunk({"content": "lo"}),
            _chunk(
                {
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": "call_1",
                            "type": "function",
                            "function": {"name": "list_tasks", "arguments": '{"status":'},
                        }
                    ]
                }
            ),
            _chunk({"tool_calls": [{"index": 0, "function": {"arguments": '"todo"}'}}]}),
            _chunk(usage={"prompt_tokens": 12, "completion_tokens": 7, "total_tokens": 19}),
        )
        return httpx2.Response(200, content=body, headers={"content-type": "text/event-stream"})

    client = AsyncOpenAI(
        api_key="k",
        base_url="http://test/v1",
        http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handler)),
    )
    llm = OpenAIChatLLM(client, "m")
    text, final = await collect(llm.stream([Msg("user", "hi")], [TOOL]))
    assert text == "Hello" and final.text == "Hello"
    assert final.tool_calls == [ToolCall("call_1", "list_tasks", {"status": "todo"})]
    assert (final.input_tokens, final.output_tokens) == (12, 7)
    sent = json.loads(seen[0].content)
    assert sent["stream_options"] == {"include_usage": True}
    assert sent["tools"][0]["function"]["name"] == "list_tasks"
    assert seen[0].headers["authorization"] == "Bearer k"


# Anthropic -------------------------------------------------------------------------------


async def test_anthropic_streams_text_tool_use_and_usage() -> None:
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        body = sse(
            {
                "type": "message_start",
                "message": {
                    "id": "msg_1",
                    "type": "message",
                    "role": "assistant",
                    "content": [],
                    "model": "m",
                    "stop_reason": None,
                    "stop_sequence": None,
                    "usage": {
                        "input_tokens": 2,
                        "cache_read_input_tokens": 10,
                        "output_tokens": 1,
                    },
                },
            },
            {
                "type": "content_block_start",
                "index": 0,
                "content_block": {"type": "text", "text": ""},
            },
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "text_delta", "text": "Hi"},
            },
            {"type": "content_block_stop", "index": 0},
            {
                "type": "content_block_start",
                "index": 1,
                "content_block": {
                    "type": "tool_use",
                    "id": "tu_1",
                    "name": "list_tasks",
                    "input": {},
                },
            },
            {
                "type": "content_block_delta",
                "index": 1,
                "delta": {"type": "input_json_delta", "partial_json": '{"status": "todo"}'},
            },
            {"type": "content_block_stop", "index": 1},
            {
                "type": "message_delta",
                "delta": {"stop_reason": "tool_use", "stop_sequence": None},
                "usage": {"output_tokens": 7},
            },
            {"type": "message_stop"},
            named=True,
        )
        return httpx2.Response(200, content=body, headers={"content-type": "text/event-stream"})

    client = AsyncAnthropic(
        api_key="k",
        base_url="http://test",
        http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handler)),
    )
    llm = AnthropicLLM(client, "m")
    messages = [Msg("system", "be brief"), Msg("user", "hi")]
    events = [e async for e in llm.stream(messages, [TOOL])]
    assert State("tool_prep", "list_tasks") in events
    text, final = await collect(llm.stream(messages, [TOOL]))
    assert text == "Hi"
    assert final.tool_calls == [ToolCall("tu_1", "list_tasks", {"status": "todo"})]
    assert (final.input_tokens, final.output_tokens) == (12, 7)
    assert final.raw[1]["type"] == "tool_use"  # the turn goes back as the API sent it
    sent = json.loads(seen[0].content)
    assert sent["system"] == "be brief" and sent["tools"][0]["input_schema"]["type"] == "object"
    assert seen[0].headers["authorization"] == "Bearer k"  # the saved key, sent as given


def test_anthropic_messages_groups_tool_results() -> None:
    calls = [ToolCall("a", "list_tasks", {}), ToolCall("b", "list_spaces", {})]
    system, turns = anthropic_messages(
        [
            Msg("system", "sys"),
            Msg("user", "hi"),
            Msg("assistant", "checking", calls),
            Msg("tool", "[]", tool_call_id="a"),
            Msg("tool", "[]", tool_call_id="b"),
        ]
    )
    assert system == "sys"
    assert [t["role"] for t in turns] == ["user", "assistant", "user"]
    assert [b["tool_use_id"] for b in turns[2]["content"]] == ["a", "b"]
    assert turns[1]["content"][1] == {
        "type": "tool_use",
        "id": "a",
        "name": "list_tasks",
        "input": {},
    }


# Agent CLIs --------------------------------------------------------------------------------


def fixture_runner(name: str, record: list[tuple[list[str], str]]):
    async def run(argv: list[str], stdin: str) -> AsyncIterator[str]:
        record.append((argv, stdin))
        for line in (FIXTURES / name).read_text().splitlines():
            yield line

    return run


async def test_claude_code_adapter_parses_stream_json() -> None:
    record: list[tuple[list[str], str]] = []
    adapter = ClaudeCodeAdapter("claude-haiku-4-5", fixture_runner("claude_stream.jsonl", record))
    text, final = await collect(
        adapter.stream([Msg("system", "sys"), Msg("user", "오늘 마감?")], [])
    )
    assert text == final.text and "장보기" in text
    assert final.cost_usd == pytest.approx(0.0226162)
    assert final.input_tokens > 0 and final.output_tokens > 0
    argv, stdin = record[0]
    assert argv[:2] == ["claude", "-p"] and "--no-session-persistence" in argv
    assert argv[argv.index("--tools") + 1] == ""  # no tools in this phase
    assert argv[argv.index("--system-prompt") + 1] == "sys"
    assert stdin == "오늘 마감?"


async def test_codex_adapter_parses_exec_json() -> None:
    record: list[tuple[list[str], str]] = []
    adapter = CodexAdapter("gpt-5", fixture_runner("codex_exec.jsonl", record))
    text, final = await collect(
        adapter.stream([Msg("user", "hi"), Msg("assistant", "yo"), Msg("user", "today?")], [])
    )
    assert text == final.text and "장보기" in text and text.startswith("Argos에서")
    assert (final.input_tokens, final.output_tokens) == (59205, 139)
    argv, stdin = record[0]
    assert argv[:3] == ["codex", "exec", "--json"] and argv[-1] == "-"
    assert "read-only" in argv and "--ignore-user-config" in argv
    assert "User: hi" in stdin and "Assistant: yo" in stdin


async def test_cli_failure_raises() -> None:
    async def failing(argv: list[str], stdin: str) -> AsyncIterator[str]:
        yield json.dumps({"type": "turn.failed", "error": {"message": "quota"}})

    with pytest.raises(LLMError, match="quota"):
        await collect(CodexAdapter("m", failing).stream([Msg("user", "x")], []))


# In-app MLX -------------------------------------------------------------------------------


class FakeMlx:
    def __init__(self, pieces: list[str]) -> None:
        self.pieces = pieces
        self.seen: list[tuple[list[dict[str, Any]], list[dict[str, Any]]]] = []
        self.thinking: list[bool] = []

    def generate(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]], thinking: bool = True
    ) -> Iterator[str]:
        self.seen.append((messages, tools))
        self.thinking.append(thinking)
        yield from self.pieces


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


async def test_mlx_keeps_one_model_and_unloads_when_idle() -> None:
    loads: list[str] = []
    clock = Clock()

    def loader(model_id: str) -> FakeMlx:
        loads.append(model_id)
        return FakeMlx(["ok"])

    runtime = MlxLocalRuntime(loader, clock)
    await runtime.run("a", lambda m: m)
    await runtime.run("a", lambda m: m)
    assert loads == ["a"]  # loaded once
    await runtime.run("b", lambda m: m)
    assert loads == ["a", "b"] and runtime.model_id == "b"  # a was replaced
    clock.now = 30
    assert not runtime.unload_if_idle(60)
    clock.now = 61
    assert runtime.unload_if_idle(60) and runtime.model_id is None
    await runtime.run("b", lambda m: m)
    assert loads == ["a", "b", "b"]  # loaded again on use


async def test_idle_time_starts_after_the_work_around_the_calls() -> None:
    """A turn waiting for an approval, or indexing between two batches, still needs it."""
    clock = Clock()
    runtime = MlxLocalRuntime(lambda _m: FakeMlx([]), clock)
    busy = True
    runtime.busy = lambda: busy
    await runtime.run("a", lambda m: m)
    clock.now = 1000
    assert not runtime.unload_if_idle(60)
    busy = False
    clock.now = 1059
    assert not runtime.unload_if_idle(60)  # counted from the end of that work
    clock.now = 1060
    assert not runtime.unload_if_idle(float("inf"))  # "never"
    assert runtime.unload_if_idle(60) and runtime.model_id is None


async def test_mlx_idle_timer_unloads_through_the_loop() -> None:
    clock = Clock()
    runtime = MlxLocalRuntime(lambda _m: FakeMlx([]), clock)
    await runtime.run("a", lambda m: m)
    clock.now = 100

    async def idle() -> float:
        return 60.0

    timer = asyncio.create_task(runtime.idle_loop(0.01, idle))
    for _ in range(100):
        if runtime.model_id is None:
            break
        await asyncio.sleep(0.01)
    timer.cancel()
    assert runtime.model_id is None


async def test_mlx_chat_parses_tool_calls_and_hides_them() -> None:
    pieces = [
        "Let me ",
        "check.<tool",
        '_call>{"name": "list_tasks", ',
        '"arguments": {"status": "todo"}}</tool_call>',
    ]
    runtime = MlxLocalRuntime(lambda _m: FakeMlx(pieces))
    text, final = await collect(MlxChatLLM(runtime, "qwen").stream([Msg("user", "hi")], [TOOL]))
    assert text == "Let me check." and final.text == "Let me check."
    assert final.tool_calls == [ToolCall("call_0", "list_tasks", {"status": "todo"})]
    assert not runtime.lock.locked()


async def test_mlx_never_holds_two_models_even_when_called_concurrently() -> None:
    import time as clock_time

    log: list[str] = []

    class Tracked(FakeMlx):
        def __init__(self, model_id: str) -> None:
            super().__init__([model_id])
            self.model_id = model_id

        def generate(
            self, messages: list[dict[str, Any]], tools: list[dict[str, Any]], thinking: bool = True
        ) -> Iterator[str]:
            log.append(f"gen {self.model_id}")
            clock_time.sleep(0.05)  # a slow generation: the other call must wait
            yield from super().generate(messages, tools)
            log.append(f"end {self.model_id}")

    def loader(model_id: str) -> FakeMlx:
        log.append(f"load {model_id}")
        return Tracked(model_id)

    runtime = MlxLocalRuntime(loader)
    results = await asyncio.gather(
        collect(MlxChatLLM(runtime, "a").stream([Msg("user", "hi")], [])),
        collect(MlxChatLLM(runtime, "b").stream([Msg("user", "hi")], [])),
    )
    assert [text for text, _ in results] == ["a", "b"]
    # Strictly one after the other: b is loaded only after a's generation ended.
    assert log == ["load a", "gen a", "end a", "load b", "gen b", "end b"]
    assert runtime.model_id == "b" and not runtime.lock.locked()


async def test_mlx_cancelled_caller_keeps_the_runtime_until_its_thread_ends() -> None:
    import threading

    release = threading.Event()
    started = threading.Event()

    def work(_model: Any) -> None:
        started.set()
        release.wait(5)

    runtime = MlxLocalRuntime(lambda _m: FakeMlx([]))
    caller = asyncio.create_task(runtime.run("a", work))
    assert await asyncio.to_thread(started.wait, 5)
    caller.cancel()
    with pytest.raises(asyncio.CancelledError):
        await caller
    # The thread still uses the model: no other load and no idle unload may happen yet.
    assert runtime.lock.locked() and not runtime.unload_if_idle(0)
    release.set()
    for _ in range(100):
        if not runtime.lock.locked():
            break
        await asyncio.sleep(0.01)
    assert not runtime.lock.locked()


async def test_mlx_load_failure_ends_the_stream_with_the_error() -> None:
    def loader(_model: str) -> FakeMlx:
        raise RuntimeError("no such model")

    runtime = MlxLocalRuntime(loader)
    with pytest.raises(RuntimeError, match="no such model"):
        await collect(MlxChatLLM(runtime, "a").stream([Msg("user", "hi")], []))
    assert not runtime.lock.locked()


async def test_locality_probe_reads_ollama_remote_models_and_the_current_url() -> None:
    asked: list[str] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        asked.append(str(request.url))
        models = [
            {"name": "qwen3:latest"},
            {"name": "big:latest", "remote_host": "https://ollama.com:443"},
        ]
        return httpx2.Response(200, json={"models": models})

    probe = LocalityProbe(transport=httpx2.MockTransport(handler))
    ollama = ModelProvider(kind="ollama", base_url="http://127.0.0.1:11434/v1", locality="device")
    await probe.refresh([ollama])
    await probe.refresh([ollama])  # cached: asked once
    assert asked == ["http://127.0.0.1:11434/api/tags"]
    # No "-cloud" suffix, but the server says it runs remotely.
    assert probe(ollama, "big") == "cloud" and probe(ollama, "big:latest") == "cloud"
    assert probe(ollama, "qwen3") == "device"
    # The stored column is not trusted: the URL decides.
    moved = ModelProvider(kind="openai", base_url="https://api.x.ai/v1", locality="device")
    assert probe(moved, "grok") == "cloud"


async def test_locality_probe_fails_closed_when_ollama_is_down_or_the_model_unknown() -> None:
    up = False

    def handler(_request: httpx2.Request) -> httpx2.Response:
        if not up:
            raise httpx2.ConnectError("down")
        return httpx2.Response(200, json={"models": [{"name": "qwen3:latest"}]})

    probe = LocalityProbe(transport=httpx2.MockTransport(handler))
    ollama = ModelProvider(kind="ollama", base_url=None, locality="device")
    await probe.refresh([ollama])
    # Unverified: the server could not say the model runs here, so it counts as cloud.
    assert probe(ollama, "qwen3") == "cloud"
    up = True
    await probe.refresh([ollama])  # an unknown list is asked again at once
    assert probe(ollama, "qwen3") == "device"
    assert probe(ollama, "mystery-alias") == "cloud"  # not on this server: unverified
    assert probe(ollama, "qwen3-cloud") == "cloud"


async def test_mlx_cancelled_queued_call_never_loads_its_model() -> None:
    import threading

    loads: list[str] = []
    release = threading.Event()
    loaded = threading.Event()

    def loader(model_id: str) -> FakeMlx:
        loads.append(model_id)
        loaded.set()
        return FakeMlx(["ok"])

    def busy(_model: Any) -> None:
        release.wait(5)

    runtime = MlxLocalRuntime(loader)
    first = asyncio.create_task(runtime.run("a", busy))
    assert await asyncio.to_thread(loaded.wait, 5)
    # A second chat queues behind it for another model, then its caller goes away.
    queued = asyncio.create_task(collect(MlxChatLLM(runtime, "b").stream([Msg("user", "hi")], [])))
    await asyncio.sleep(0.05)
    queued.cancel()
    await asyncio.gather(queued, return_exceptions=True)
    release.set()
    await first
    await asyncio.sleep(0.05)
    assert loads == ["a"] and runtime.model_id == "a"  # b was never loaded
    assert not runtime.lock.locked()


async def test_mlx_chat_thinks_when_the_composer_or_the_models_default_says_so() -> None:
    model = FakeMlx(["정리한 글"])
    runtime = MlxLocalRuntime(lambda _m: model)
    llm = MlxChatLLM(runtime, "m")
    assert (await complete(llm, [Msg("user", "a")])).text == "정리한 글"
    apply_effort(llm, "on")
    await complete(llm, [Msg("user", "b")])
    assert model.thinking == [False, True]
    model.thinking.clear()
    for thinks in (False, True):
        runtime.thinks = lambda _m, default=thinks: default
        for effort in (None, "off", "on"):
            apply_effort(llm, effort)
            await complete(llm, [Msg("user", "c")])
    assert model.thinking == [False, False, True, True, False, True]


def states(events: list[Any]) -> list[tuple[str, str | None]]:
    """The states in order, each once until it changes."""
    said: list[tuple[str, str | None]] = []
    for e in events:
        now = ("text", None) if isinstance(e, TextDelta) else None
        now = (e.name, e.tool) if isinstance(e, State) else now
        if now and said[-1:] != [now]:
            said.append(now)
    return said


async def test_an_in_app_model_says_what_it_is_doing() -> None:
    call = '<tool_call>{"name": "list_tasks", "arguments": {}}</tool_call>'
    model = Replies(list(f"볼게요. {call[:-20]}"), list(call), list("네"))
    llm = MlxChatLLM(MlxLocalRuntime(lambda _m: model), "m")
    first = [e async for e in llm.stream([Msg("user", "할 일?")], [TOOL])]
    assert states(first) == [
        ("loading", None),
        ("reading", None),
        ("text", None),
        ("tool_prep", None),  # before its name is written
        ("tool_prep", "list_tasks"),
        ("redo", None),
        ("text", None),
        # The second try stays "redo".
    ]
    second = [e async for e in llm.stream([Msg("user", "고마워")], [TOOL])]
    assert states(second) == [("reading", None), ("text", None)]  # already loaded


async def test_a_server_that_sends_reasoning_and_tool_calls_is_told_of() -> None:
    call = {"index": 0, "id": "c", "function": {"name": "list_tasks", "arguments": "{}"}}
    body = sse(
        _chunk({"content": None, "reasoning": "hm"}),
        _chunk({"content": "네"}),
        _chunk({"tool_calls": [call]}),
    )
    reply = httpx2.Response(200, content=body, headers={"content-type": "text/event-stream"})
    client = AsyncOpenAI(
        api_key="k",
        base_url="http://test/v1",
        http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(lambda _r: reply)),
    )
    events = [e async for e in OpenAIChatLLM(client, "m").stream([Msg("user", "hi")], [TOOL])]
    assert states(events) == [("thinking", None), ("text", None), ("tool_prep", "list_tasks")]


async def test_mlx_side_calls_do_not_replace_the_kept_prompt_cache() -> None:
    class Memoed(FakeMlx):
        memo: object = None
        stop: object = None

    loaded = Memoed(["ok"])
    runtime = MlxLocalRuntime(lambda _m: loaded)
    await collect(MlxChatLLM(runtime, "m").stream([Msg("user", "hi")], []))
    assert loaded.memo is runtime.memo
    side = MlxChatLLM(runtime, "m")  # the router, a rewrite
    side.keep_prompt = False
    await collect(side.stream([Msg("user", "hi")], []))
    assert loaded.memo is None


def test_a_cancelled_prefill_stops_between_chunks_and_keeps_nothing() -> None:
    stop = threading.Event()
    steps: list[int] = []

    def step(chunk: list[int]) -> None:
        steps.append(len(chunk))
        stop.set()  # the caller goes away during the first chunk

    memo = PromptMemo()
    with pytest.raises(runtime_module._Skipped):  # pyright: ignore[reportPrivateUsage]
        memo.cache_for(
            "m", list(range(5000)), 100, list[int], lambda _c, part: prefill(part, step, stop)
        )
    assert steps == [100] and memo.kept == [] and memo.model_id is None


def test_a_prefill_cancelled_during_its_last_chunk_keeps_nothing() -> None:
    stop = threading.Event()

    def step(_chunk: list[int]) -> None:
        stop.set()

    memo = PromptMemo()
    with pytest.raises(runtime_module._Skipped):  # pyright: ignore[reportPrivateUsage]
        memo.cache_for(
            "m", list(range(1100)), 0, list[int], lambda _c, part: prefill(part, step, stop)
        )
    assert memo.kept == [] and memo.model_id is None


class KVCache:
    def __init__(self) -> None:
        self.offset = 0
        self.keys = self.values = SimpleNamespace(shape=(1, 1, 1, 64))
        self.state = None

    def to_quantized(self, bits: int) -> SimpleNamespace:
        return SimpleNamespace(offset=self.offset, state=None, bits=bits)


class Chunk(list[int]):
    def __getitem__(self, _key: Any) -> Any:
        return self  # mx.array(chunk)[None]: a batch of one

    def tolist(self) -> list[int]:
        return list(self)


def fake_mlx_lm(
    monkeypatch: pytest.MonkeyPatch, stream_generate: Callable[..., Any], **tokenizer: Any
) -> Any:
    """`_mlx_load` over fake mlx-lm modules: one character per token, a plain template
    (with `think`: a Qwen-style one that opens reasoning when thinking is on)."""

    def model(chunk: Chunk, cache: list[Any]) -> None:
        for layer in cache:
            layer.offset += len(chunk)

    def render(chat: list[dict[str, str]], **options: Any) -> str:
        text = "".join(m["role"][0] + m["content"] for m in chat)
        if not tokenizer.get("has_thinking"):
            return text
        return text + ("<think>\n" if options["enable_thinking"] else "<think>\n\n</think>\n\n")

    def encode(text: str, **_: Any) -> list[int]:
        return [ord(c) for c in text]

    def nothing(*_: Any) -> None:
        return None

    def new_cache(*_: Any) -> list[Any]:
        return [KVCache()]

    wrapper = SimpleNamespace(
        **{
            "chat_template": "",
            "has_tool_calling": False,
            "has_thinking": False,
            "bos_token": None,
            "apply_chat_template": render,
            "encode": encode,
            **tokenizer,
        }
    )

    def load(*_: Any) -> tuple[Any, Any]:
        return model, wrapper

    fakes = {
        "mlx_lm": SimpleNamespace(load=load, stream_generate=stream_generate),
        "mlx_lm.models.cache": SimpleNamespace(KVCache=KVCache, make_prompt_cache=new_cache),
        "mlx.core": SimpleNamespace(array=Chunk, eval=nothing, clear_cache=nothing),
    }
    monkeypatch.setattr(runtime_module.importlib, "import_module", fakes.__getitem__)
    return runtime_module._mlx_load("m")  # pyright: ignore[reportPrivateUsage]


@pytest.mark.parametrize("keep_prompt", [True, False])  # False: router, rewrites
def test_mlx_long_prompts_get_8_bit_kv_from_the_first_token_over_the_limit(
    monkeypatch: pytest.MonkeyPatch, keep_prompt: bool
) -> None:
    """Prompts of 8192..8199 tokens too: the memo leaves the last TAIL tokens to mlx-lm."""

    caches: list[list[Any]] = []

    def stream_generate(*_args: Any, prompt_cache: list[Any], **_kw: Any) -> list[Any]:
        caches.append(prompt_cache)
        return []

    loaded = fake_mlx_lm(monkeypatch, stream_generate)
    loaded.memo = PromptMemo() if keep_prompt else None
    for length in (8190, 8192, 8199):  # prompt tokens: "u" + the text
        list(loaded.generate([{"role": "user", "content": "x" * (length - 1)}], []))
    assert [type(c[0]).__name__ for c in caches] == [
        "KVCache",
        "SimpleNamespace",
        "SimpleNamespace",
    ]


@pytest.mark.parametrize(
    ("start", "end", "inside", "text"),
    [
        # Qwen/LFM with thinking on: the prompt opened it, the model only ends it.
        ("<think>", "</think>", True, "Let me add 2 and 2.</think>\n\n4 입니다."),
        # Gemma: the model opens its thought channel itself.
        ("<|channel>thought", "<channel|>", False, "<|channel>thought\n2+2<channel|>4 입니다."),
        # A stray end marker (reasoning it never opened) is dropped too.
        ("<think>", "</think>", False, "</think>4 입니다."),
        # Nested reasoning stays hidden until its outer block ends, tool syntax included.
        (
            "<think>",
            "</think>",
            True,
            'a<think>b</think><tool_call>{"x"}</tool_call></think>4 입니다.',
        ),
        ("<think>", "</think>", False, "<think>a<think>b</think>c</think>4 입니다."),
    ],
)
def test_reasoning_never_reaches_the_answer_even_split_across_pieces(
    start: str, end: str, inside: bool, text: str
) -> None:
    for size in (1, 2, 3, 5, len(text)):
        hidden = Reasoning(start, end, inside)
        pieces = [text[i : i + size] for i in range(0, len(text), size)]
        shown = [hidden.feed(p) for p in pieces] + [hidden.flush()]
        assert "".join(shown) == "4 입니다.", size


async def test_mlx_thinking_on_hides_the_reasoning_and_keeps_tool_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    prompts: list[list[int]] = []
    out = (
        "Lookin",
        "g up tasks.</th",
        "ink>\n\n볼게요 <tool_call>",
        '{"name": "list_tasks"}</tool_call>',
    )

    def stream_generate(_m: Any, _t: Any, tokens: list[int], **kw: Any) -> Iterator[Any]:
        prompts.append(tokens)
        # The answer keeps its own tokens: reasoning, its forced close, start and end aside.
        budget = runtime_module.ANSWER_TOKENS + runtime_module.THINK_TOKENS + 2
        assert "logits_processors" in kw and kw["max_tokens"] == budget
        yield from (SimpleNamespace(text=t) for t in out)

    think = {"think_start": "<think>", "think_end": "</think>"}
    ids = {"think_start_tokens": (1,), "think_end_tokens": (2,)}

    def nothing(*_: Any) -> None:
        return None

    loaded = fake_mlx_lm(monkeypatch, stream_generate, has_thinking=True, **think, **ids)
    monkeypatch.setattr(runtime_module, "close_reasoning", nothing)
    llm = MlxChatLLM(MlxLocalRuntime(lambda _m: loaded), "m")
    apply_effort(llm, "on")
    text, final = await collect(llm.stream([Msg("user", "할 일?")], [TOOL]))
    assert text.strip() == final.text == "볼게요" and [c.name for c in final.tool_calls] == [
        "list_tasks"
    ]
    seen = states([e async for e in llm.stream([Msg("user", "할 일?")], [TOOL])])
    assert seen[:2] == [("reading", None), ("thinking", None)] and ("text", None) in seen
    assert seen.index(("thinking", None)) < seen.index(("text", None))
    assert "".join(map(chr, prompts[0])).endswith("<think>\n")


async def test_a_named_step_reaches_the_template_and_the_highest_may_think_longer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    told: list[dict[str, Any]] = []
    limits: list[int] = []

    def render(_chat: Any, **options: Any) -> str:
        told.append({k: options.get(k) for k in ("enable_thinking", "reasoning_effort")})
        return "u<think>"

    def stream_generate(*_: Any, **kw: Any) -> Iterator[Any]:
        limits.append(kw["max_tokens"] - runtime_module.ANSWER_TOKENS)
        yield SimpleNamespace(text="</think>네")

    def nothing(*_: Any) -> None:
        return None

    loaded = fake_mlx_lm(
        monkeypatch,
        stream_generate,
        has_thinking=True,
        think_start="<think>",
        think_end="</think>",
        think_start_tokens=(1,),
        think_end_tokens=(2,),
        apply_chat_template=render,
    )
    monkeypatch.setattr(runtime_module, "close_reasoning", nothing)
    runtime = MlxLocalRuntime(lambda _m: loaded)
    seen: list[tuple[Any, Any, int]] = []
    # In turn on the same loaded model: no step stays behind for the next call.
    for effort in ("low", "xhigh", "on", "high", "off", None):
        llm = MlxChatLLM(runtime, "m")  # None: a side call, which nothing is applied to
        if effort:
            apply_effort(llm, effort)
        told.clear()
        await complete(llm, [Msg("user", "a")])
        assert all(t == told[0] for t in told)  # the marks of the kept prompt too
        seen.append((*told[0].values(), limits[-1]))
    short, long = runtime_module.THINK_TOKENS + 2, runtime_module.THINK_TOKENS_MOST + 2
    assert seen == [
        (True, "low", short),
        (True, "xhigh", long),
        (True, None, short),
        (True, "high", short),
        (False, None, 0),
        (False, None, 0),
    ]


class Logits(list[float]):
    shape = (1, 5)


STUCK = 1000


class Ids(list[int]):
    def tolist(self) -> list[int]:
        return list(self)

    def __getitem__(self, key: Any) -> Any:
        return Ids(cast(list[int], list(self)[key]))  # tokens[offset:]: still a token array


@pytest.mark.parametrize(
    ("wants", "budget", "picked"),
    [
        # 2 reasoning tokens + wrap-up, end, tail = the budget of 5; then the model is free,
        # but cannot open reasoning again (its pick 1 becomes 0).
        ([0, 0, 0, 0, 0, 1], 5, [0, 0, 3, 2, 4, 0]),
        # A nested block is open when the close begins: one end marker per block.
        ([1] + [0] * 6, 6, [1, 0, 3, 2, 2, 4, 0]),
        # Closed by itself, then opened again: the budget counts both blocks.
        ([0, 2, 1, 0, 0, 0, 0], 6, [0, 2, 1, 3, 2, 4, 0]),
        # In a loop: at once, with most of the budget left.
        ([0, 0, 0, 1], STUCK, [3, 2, 4, 0]),
    ],
)
@pytest.mark.parametrize("guesses", [[], [0], [0, 0, 0], [2, 0, 1], [1, 1, 1]])
def test_reasoning_past_its_budget_or_stuck_is_closed_by_force(
    monkeypatch: pytest.MonkeyPatch,
    wants: list[int],
    budget: int,
    picked: list[int],
    guesses: list[int],
) -> None:
    """Token ids: 0 reasoning, 1 start, 2 end, 3 the wrap-up line, 4 the blank line.
    `guesses`: what dotori also asks about at each step and then takes back."""

    class Arange:
        def __init__(self, _size: int) -> None: ...

        def __eq__(self, token: object) -> Any:  # mx.arange(n) == token: that id's mask
            return token

    def where(token: int, yes: float | list[float], no: float | list[float]) -> list[float]:
        def at(v: float | list[float], i: int) -> float:
            return v[i] if isinstance(v, list) else v

        return [at(yes, i) if i == token else at(no, i) for i in range(5)]

    def full(shape: tuple[int, int], value: float) -> list[float]:
        return [value] * shape[-1]

    mx = SimpleNamespace(inf=float("inf"), arange=Arange, where=where, full=full)
    monkeypatch.setattr(runtime_module.importlib, "import_module", {"mlx.core": mx}.__getitem__)
    stuck = threading.Event()
    if budget == STUCK:
        stuck.set()
    process = close_reasoning(
        [1], [2], [3], [4], inside=True, offset=2, budget=budget, enough=stuck
    )
    tokens, got = Ids([9, 9]), list[int]()
    for want in wants:  # the model's own pick at each step
        logits = process(tokens, Logits([1.0 if i == want else 0.0 for i in range(5)]))
        for n in range(len(guesses)):
            process(Ids([*tokens, *guesses[: n + 1]]), Logits([1.0] * 5))
        got.append(next(i for i, v in enumerate(logits) if v == max(logits)))
        tokens = Ids([*tokens, got[-1]])
    assert got == picked


def test_a_model_mlx_lm_cannot_read_runs_through_mlx_vlm(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """LFM3: mlx-lm refuses the architecture, so mlx-vlm loads the weights and mlx-lm the
    tokenizer; mlx-lm's generation then calls the language part as one of its own."""
    (tmp_path / "config.json").write_text(json.dumps({"text_config": {"eos_token_id": [7]}}))
    fed: list[Any] = []

    class Language:
        layers = ["layer"]

        def __call__(self, inputs: Any, cache: Any = None) -> Any:
            fed.append(list(inputs))
            return SimpleNamespace(logits="logits")

        def make_cache(self) -> list[Any]:
            return [KVCache()]

    tokenizer_args: list[Any] = []

    def load_tokenizer(folder: Path, eos_token_ids: Any = None) -> Any:
        tokenizer_args.append((folder, eos_token_ids))

        def render(chat: list[dict[str, str]], **_: Any) -> str:
            return chat[-1]["content"]

        def encode(text: str, **_: Any) -> list[int]:
            return [ord(c) for c in text]

        return SimpleNamespace(
            has_thinking=False,
            has_tool_calling=False,
            bos_token=None,
            apply_chat_template=render,
            encode=encode,
        )

    def refuse(_path: str) -> Any:
        raise ValueError("Model type lfm3 not supported.")

    def stream_generate(model: Any, _tokenizer: Any, tokens: list[int], **_: Any) -> Any:
        assert model(tokens) == "logits" and model.layers == ["layer"]
        yield SimpleNamespace(text="ok")

    def make_prompt_cache(model: Any) -> list[Any]:
        return model.make_cache()

    def vlm_load(_folder: str) -> tuple[Any, None]:
        return SimpleNamespace(language_model=Language()), None

    def nothing(*_: Any) -> None:
        return None

    fakes = {
        "mlx_lm": SimpleNamespace(load=refuse, stream_generate=stream_generate),
        "mlx_lm.models.cache": SimpleNamespace(
            KVCache=KVCache, make_prompt_cache=make_prompt_cache
        ),
        "mlx_lm.utils": SimpleNamespace(load_tokenizer=load_tokenizer),
        "mlx_vlm": SimpleNamespace(load=vlm_load),
        "mlx.core": SimpleNamespace(array=Chunk, eval=nothing, clear_cache=nothing),
    }
    monkeypatch.setattr(runtime_module.importlib, "import_module", fakes.__getitem__)
    loaded = runtime_module._mlx_load(str(tmp_path))  # pyright: ignore[reportPrivateUsage]
    out = "".join(loaded.generate([{"role": "user", "content": "hello world, hello"}], []))
    assert out == "ok" and tokenizer_args == [(tmp_path, [7])]
    assert fed and fed[-1] == [ord(c) for c in "hello world, hello"][-runtime_module.TAIL :]
    with pytest.raises(ValueError, match="not supported"):  # a repo name: nothing to fall back on
        runtime_module._mlx_load("org/unknown-model")  # pyright: ignore[reportPrivateUsage]


class SsdState:
    """Stands in for dotori.model.State: goes back only to a mark, and cannot be used while it
    is lent."""

    def __init__(self, tokens: list[Any]) -> None:
        self.words, self.layers = None, dict[int, Any]()
        self.tokens, self.lent = tokens, False

    def mark(self) -> int:
        assert not self.lent
        return len(self.tokens)

    def back(self, mark: int) -> None:
        assert not self.lent and mark <= len(self.tokens)
        del self.tokens[mark:]

    @contextmanager
    def lend(self) -> Generator["SsdState"]:
        assert not self.lent
        self.lent = True
        try:
            yield SsdState(list(self.tokens))
        finally:
            self.lent = False


class SsdEngine:
    """Stands in for dotori.engine.Engine: remembers what it was given to read, and answers
    "a" for as long as it is asked to."""

    picture_id = ord("#")

    def __init__(self, folder: str, pool_gb: float, matrices: Path | None, turbo: Any) -> None:
        self.turbos, self.trouble = [turbo], ""
        self.matrices = matrices
        self.folder, self.closed, self.answering = folder, False, False
        self.pool_gb = pool_gb
        self.read: list[Any] = []  # since the test last cleared it
        self.heard: list[list[Any]] = []  # the whole prompt of each answer
        self.rules: list[list[Any]] = []
        self.picks: list[Any] = []
        self.counts: list[int] = []
        self.says: list[str] = []  # its next answers

    def tune(self, turbo: Any) -> None:
        assert not self.answering
        self.turbos.append(turbo)
        self.trouble = "it cannot be loaded" if turbo else ""

    def numbers(self, ids: list[Any]) -> list[int]:
        return [ord("#") if isinstance(i, tuple) else i for i in ids]

    def state(self) -> Any:
        return SsdState([])

    def read_all(self, ids: list[Any], state: Any, stop: Callable[[], bool]) -> None:
        assert not state.lent
        for i in range(0, len(ids), 2048):
            if stop():
                return
            state.tokens += ids[i : i + 2048]
            self.read += ids[i : i + 2048]

    def stream(
        self, ids: list[Any], state: Any, count: int, pick: Any, processors: list[Any]
    ) -> Iterator[int]:
        self.read_all(ids, state, lambda: False)
        self.heard.append(list(state.tokens))
        self.rules.append(list(processors))
        self.picks.append(pick)
        self.counts.append(count)
        self.answering = True
        says = self.says.pop(0) if self.says else None
        try:
            for i in range(count if says is None else min(count, len(says))):
                token = ord(says[i] if says else "a")
                state.tokens.append(token)
                yield token
        finally:
            self.answering = False

    def close(self) -> None:
        self.closed = True


class Circles:
    """Stands in for dotori.lm.Repeats: the same letter eight times is a loop."""

    def __init__(self, _vocab: dict[str, int]) -> None:
        self.reset()

    def reset(self) -> None:
        self.said: list[int] = []

    def add(self, token: int) -> bool:
        self.said.append(token)
        return len(self.said) >= 8 and len(set(self.said[-8:])) == 1

    @property
    def start(self) -> int:
        return len(self.said) - 8


class SsdModel:
    """Stands in for dotori.lm.Model."""

    def __init__(self, engine: SsdEngine) -> None:
        self.engine = engine

    def make_cache(self) -> list[Any]:
        return [SimpleNamespace(held=self.engine.state(), state=[])]


class Letters:
    """A streaming detokenizer: one letter per token."""

    last_segment = ""

    def add_token(self, token: int) -> None:
        self.last_segment = chr(token)

    def finalize(self) -> None:
        self.last_segment = ""


@dataclass(frozen=True)
class Shown:
    """Stands in for dotori.pictures.Picture: three tokens, equal when its file is."""

    data: bytes

    @classmethod
    def open(cls, data: bytes) -> "Shown":
        return cls(data)


def turbo_of(*, experts: int) -> int:
    return experts


def fake_dotori(
    monkeypatch: pytest.MonkeyPatch, folder: Path, thinks: bool = False
) -> list[SsdEngine]:
    """A model folder that stays on the SSD, and the engines opened for it."""
    (folder / "experts.bin").touch()
    (folder / "config.json").write_text(json.dumps({"eos_token_id": 7, "vision_config": {}}))
    engines: list[SsdEngine] = []

    def engine(source: str, **options: Any) -> SsdEngine:
        engines.append(SsdEngine(source, **options))
        return engines[-1]

    def load_tokenizer(_folder: Path, eos_token_ids: Any = None) -> Any:
        def text(content: Any) -> str:
            if content is None or isinstance(content, str):  # none with a tool call
                return content or ""
            return "".join("#" if p["type"] == "image" else p["text"] for p in content)

        def render(chat: list[dict[str, Any]], **options: Any) -> str:
            if not thinks:
                return "".join(text(m["content"]) for m in chat)
            assert options["preserve_thinking"] is True
            before = "".join(m.get("reasoning_content", "") + text(m["content"]) for m in chat)
            return before + "<t>"

        def encode(text: str, **_: Any) -> list[int]:
            return [ord(c) for c in text]

        return SimpleNamespace(
            has_thinking=thinks,
            think_start="<t>",
            think_end="</t>",
            think_start_tokens=encode("<t>"),
            think_end_tokens=encode("</t>"),
            has_tool_calling=False,
            bos_token=None,
            apply_chat_template=render,
            encode=encode,
            get_vocab=dict[str, int],
            detokenizer=Letters(),
        )

    def no_stray_chinese(_vocab: dict[str, int]) -> str:
        return "no stray Chinese"

    def asked_in_chinese(messages: list[dict[str, Any]]) -> bool:
        return "漢字" in messages[-1]["content"]

    def asked_in_korean(messages: list[dict[str, Any]]) -> bool:
        return "한국어" in messages[-1]["content"]

    def chooser(temperature: float, top_p: float, top_k: int, floor: float = 0) -> Any:
        return temperature, top_p, top_k, floor

    def other_than(words: list[int], said: int) -> Any:
        return "not", "".join(map(chr, words)), said

    def place(ids: list[int], pictures: list[Shown], mark: int) -> list[Any]:
        left, out = iter(pictures), list[Any]()
        for i in ids:
            picture = next(left) if i == mark else None
            out += [(picture, n) for n in range(3)] if picture else [i]
        return out

    def nothing(*_: Any) -> None:
        return None

    def join(parts: list[Any]) -> list[Any]:
        return [i for part in parts for i in part]

    def new_cache(model: Any) -> list[Any]:
        return model.make_cache()

    fakes = {
        "mlx_lm": SimpleNamespace(),
        "mlx_lm.models.cache": SimpleNamespace(KVCache=KVCache, make_prompt_cache=new_cache),
        "mlx_lm.utils": SimpleNamespace(load_tokenizer=load_tokenizer),
        "mlx.core": SimpleNamespace(
            array=Chunk, concatenate=join, eval=nothing, clear_cache=nothing
        ),
        "dotori.engine": SimpleNamespace(Engine=engine),
        "mlx_lm.sample_utils": SimpleNamespace(),
        "dotori.lm": SimpleNamespace(
            Model=SsdModel,
            no_stray_chinese=no_stray_chinese,
            asked_in_chinese=asked_in_chinese,
            asked_in_korean=asked_in_korean,
            chooser=chooser,
            Repeats=Circles,
            other_than=other_than,
        ),
        "dotori.turbo": SimpleNamespace(Turbo=turbo_of),
        "dotori.pictures": SimpleNamespace(Picture=Shown, place=place),
    }
    real = runtime_module.importlib.import_module

    def module(name: str) -> Any:
        return fakes.get(name) or real(name)

    monkeypatch.setattr(runtime_module.importlib, "import_module", module)
    return engines


async def test_a_model_that_stays_on_the_ssd_runs_in_its_own_engine(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    engines = fake_dotori(monkeypatch, tmp_path)
    runtime = MlxLocalRuntime()
    llm = MlxChatLLM(runtime, str(tmp_path))
    llm.answer_tokens = 2

    async def ask(text: str) -> str:
        done = [e async for e in llm.stream([Msg("user", text)], []) if isinstance(e, Completion)]
        return done[0].text

    def heard() -> str:
        return "".join(map(chr, engines[0].heard[-1]))

    first = "x" * 3000
    assert await ask(first) == "aa"
    (used,) = engines
    assert used.folder == str(tmp_path) and heard() == first and not used.answering
    used.read.clear()
    # What was read before is not read again, and the answer did not get into it.
    assert await ask(first + "y" * 100) == "aa" and heard() == first + "y" * 100
    assert len(used.read) == 100 + runtime_module.TAIL
    # A long side call reads its own prompt, and the chat still goes on from what it had.
    llm.keep_prompt = False
    assert await ask("z" * 3000) == "aa" and heard() == "z" * 3000
    llm.keep_prompt = True
    used.read.clear()
    longer = first + "y" * 100 + "w" * 50
    assert await ask(longer) == "aa" and heard() == longer
    assert len(used.read) == 50 + runtime_module.TAIL
    used.rules.clear()
    await ask("한국어")
    await ask("漢字의 뜻은?")
    assert used.rules == [["no stray Chinese"], []]
    # Unlikely words are left out where the user writes Korean, with the maker's values kept.
    runtime.sampling = lambda _model, _thinking, _pictures: Sampling(0.7, 0.8, 20)
    used.picks.clear()
    await ask("한국어")
    await ask("English")
    llm.greedy = True
    await ask("한국어")
    assert used.picks == [(0.7, 0.8, 20, 0.10), (0.7, 0.8, 20, 0), None]
    held = weakref.ref(used)
    runtime.unload()
    assert used.closed and len(engines) == 1
    engines.clear()
    del used
    assert held() is None  # its memory is back, without another collection


@pytest.mark.parametrize("prompt", ["question", "x" * 3000])
async def test_an_answer_that_goes_round_in_circles_asks_what_to_do(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, prompt: str
) -> None:
    engines = fake_dotori(monkeypatch, tmp_path)
    runtime = MlxLocalRuntime()
    llm = MlxChatLLM(runtime, str(tmp_path))
    llm.can_ask, llm.answer_tokens = lambda: True, 50
    choices: list[RepeatChoice] = []
    asked: list[int] = []
    says: list[str] = []

    async def ask(extra: int) -> RepeatChoice:
        async with asyncio.timeout(1), runtime.lock:  # another chat may use the model now
            asked.append(extra)
        return choices.pop(0)

    async def answer() -> tuple[str, str]:
        """What the screen ends up with, and what is saved."""
        for list_ in (asked, *(getattr(engines[0], n) for n in ("heard", "rules", "counts"))):
            list_.clear()
        engines[0].says = list(says)
        screen, saved = "", ""
        async for event in llm.stream([Msg("user", prompt)], []):
            if isinstance(event, Rewind):
                screen = screen[: len(screen) - event.count]
            elif isinstance(event, TextDelta):
                screen += event.text
            elif isinstance(event, Completion):
                saved = event.text
        return screen, saved

    llm.ask = ask
    async for _ in llm.stream([Msg("user", "hello")], []):
        pass
    (engine,) = engines
    llm.stop_repeats = True
    seen = min(len(prompt), runtime_module.TAIL)  # of the prompt, by the processors

    # Anew: from before the loop, with another word there; once more: from twice as far back.
    choices[:], says[:] = ["anew", "anew"], ["12345678bbbbbbbbbb", "9cccccccc", "done"]
    assert await answer() == ("1234done", "1234done")
    assert asked == [8, 13]  # what was on the screen of the loop and, then, behind the cut
    assert ["".join(map(chr, h)) for h in engine.heard] == [
        prompt,
        prompt + "12345678",
        prompt + "1234",
    ]
    assert engine.counts == [50, 42, 46]
    assert [[r for r in rules if r[0] == "not"] for rules in named(engine.rules)] == [
        [],
        [("not", "b", seen + 8)],
        [("not", "5", seen + 4)],
    ]

    # On: as it was, with all its tokens, and no more questions in this answer.
    choices[:], says[:] = ["on"], ["ok bbbbbbbb", "bbbbbbbbbb."]
    assert await answer() == ("ok " + "b" * 18 + ".",) * 2 and asked == [8]
    assert "".join(map(chr, engine.heard[1])) == prompt + "ok bbbbbbbb"

    # The end: what came before the loop.
    choices[:], says[:] = ["end"], ["ok bbbbbbbbbb"]
    with pytest.raises(RepeatedError) as stopped:
        await answer()
    assert (stopped.value.text, stopped.value.extra, asked) == ("ok ", 8, [8])

    # Nobody to ask: the same. The switch off: no loop is looked for.
    llm.can_ask = lambda: False
    with pytest.raises(RepeatedError) as stopped:
        await answer()
    assert (stopped.value.text, asked) == ("ok ", [])
    llm.stop_repeats = False
    assert await answer() == ("ok bbbbbbbbbb",) * 2


def named(rules: list[list[Any]]) -> list[list[Any]]:
    """Each answer's rules by what they are, also when they are shown the kept words first."""
    return [[r.args[1] if isinstance(r, partial) else r for r in given] for given in rules]


async def test_an_answer_from_the_ssd_engine_ends_at_once_when_stopped(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    engines = fake_dotori(monkeypatch, tmp_path)
    runtime = MlxLocalRuntime()
    llm = MlxChatLLM(runtime, str(tmp_path))
    llm.answer_tokens = 1 << 40  # would never end by itself
    stream = llm.stream([Msg("user", "x" * 2000)], [])
    async for event in stream:
        if isinstance(event, TextDelta):
            break
    await cast(Any, stream).aclose()
    async with runtime.lock:  # the thread ended too
        pass
    assert not engines[0].answering
    assert len(runtime.memo.kept) == 1  # and the next question goes on from what it read


async def test_another_pool_waits_for_the_answer_and_keeps_what_was_read(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    engines = fake_dotori(monkeypatch, tmp_path)
    runtime = MlxLocalRuntime()
    llm = MlxChatLLM(runtime, str(tmp_path))
    llm.answer_tokens = 2
    first = "x" * 3000

    async def ask(text: str) -> None:
        async for _ in llm.stream([Msg("user", text)], []):
            pass

    await ask(first)
    assert engines[0].pool_gb == 4.5
    runtime.apply_pool()  # the same pool: nothing to do
    assert not engines[0].closed

    runtime.pool = "3.0"
    async with runtime.lock:  # an answer is being written
        runtime.apply_pool()
    runtime.busy = lambda: True  # and a turn between two answers
    runtime.apply_pool()
    await ask(first)
    assert len(engines) == 1 and not engines[0].closed

    runtime.busy = lambda: False
    runtime.apply_pool()
    assert engines[0].closed and runtime.model_id is None
    (tmp_path / "matrices.safetensors").touch()  # it came meanwhile
    await ask(first + "y" * 100)
    assert [e.matrices for e in engines] == [None, tmp_path / "matrices.safetensors"]
    assert engines[1].pool_gb == 3.0
    assert len(engines[1].read) == 100 + runtime_module.TAIL  # the rest it knew


async def test_its_thoughts_come_with_the_answer_and_go_back_with_the_next_question(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    engines = fake_dotori(monkeypatch, tmp_path, thinks=True)
    llm = MlxChatLLM(MlxLocalRuntime(), str(tmp_path))
    llm.thinking = llm.keep_thoughts = True
    await llm.runtime.run(str(tmp_path), lambda _m: None)  # opens the engine
    engines[0].says = ["hm, two</t>\n\n2", "three</t>3", "four</t>4"]

    async def ask(*messages: Msg) -> Completion:
        return (await collect(llm.stream(list(messages), [])))[-1]

    one = await ask(Msg("user", "1+1?"))
    assert (one.text, one.thoughts) == ("2", "hm, two")
    assert one.input_tokens == len(engines[0].heard[-1])  # all of it, also what it knew
    said = Msg("assistant", one.text, thoughts=one.thoughts)
    await ask(Msg("user", "1+1?"), said, Msg("user", "1+2?"))
    heard = "".join(map(chr, engines[0].heard[-1]))
    assert heard.startswith("1+1?hm, two21+2?<t>")
    llm.keep_thoughts = False
    assert (await ask(Msg("user", "2+2?"))).thoughts == ""


@pytest.mark.parametrize("fewest", [8, 5])  # 5: only with the file of better weights
async def test_turbo_mode_is_switched_between_answers_without_another_load(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    fewest: int,
) -> None:
    if fewest == 5:
        (tmp_path / "matrices.safetensors").touch()
    engines = fake_dotori(monkeypatch, tmp_path)
    runtime = MlxLocalRuntime()
    llm = MlxChatLLM(runtime, str(tmp_path))
    llm.answer_tokens = 2
    assert runtime.turbo == "on"
    modes: list[TurboMode] = ["off", "off", "on", "on", "extreme", "off", "extreme"]
    for turbo in modes:
        runtime.turbo = turbo
        await collect(llm.stream([Msg("user", "hello")], []))
    (engine,) = engines
    assert engine.turbos == [None, 8, fewest, None, fewest]
    told = [r.getMessage() for r in caplog.records if "turbo" in r.getMessage()]
    assert set(told) == {"part of turbo mode is off: it cannot be loaded"}
    runtime.unload()
    await collect(llm.stream([Msg("user", "hello")], []))
    assert engines[1].turbos == [fewest]


def test_memory_pressure_is_read_on_macos_only(monkeypatch: pytest.MonkeyPatch) -> None:
    if sys.platform == "darwin":
        assert runtime_module.memory_pressure() in (1, 2, 4)
    monkeypatch.setattr(sys, "platform", "linux")
    assert runtime_module.memory_pressure() is None


async def test_the_ssd_engine_sees_pictures_and_knows_them_again(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    engines = fake_dotori(monkeypatch, tmp_path)
    runtime = MlxLocalRuntime()
    llm = MlxChatLLM(runtime, str(tmp_path))
    llm.answer_tokens, llm.takes_images = 1, True
    photo = tmp_path / "photo.jpg"
    photo.write_bytes(b"photo")
    shot = base64.b64encode(b"screen").decode()
    asked = [Msg("user", "x" * 2000), Msg("user", "y" * 20, pictures=[str(photo)])]
    result = Msg("tool", "z" * 20, tool_call_id="1", images=[shot])

    def tokens(data: bytes) -> list[Any]:
        return [(Shown(data), n) for n in range(3)]

    await collect(llm.stream(asked, []))
    (used,) = engines
    x, y, z = ([ord(c)] * n for c, n in (("x", 2000), ("y", 20), ("z", 20)))
    assert used.heard == [[*x, *tokens(b"photo"), *y]]
    used.read.clear()
    await collect(llm.stream([*asked, result], []))
    assert used.heard[-1] == [*x, *tokens(b"photo"), *y, *z, *tokens(b"screen")]
    assert len(used.read) == runtime_module.TAIL + 20 + 3  # not the photo again
    photo.write_bytes(b"other")  # another picture in the same place is not taken for it
    await collect(llm.stream([*asked, result], []))
    assert used.heard[-1][2000:2003] == tokens(b"other")
    await collect(llm.stream([Msg("user", "hi")], []))
    assert len(engines) == 1 and runtime.model_id == str(tmp_path)  # words and pictures alike


class Replies:
    """An in-app model that writes one reply per call (the last one again after that)."""

    answer_tokens = 0  # set by MlxChatLLM before each generation

    def __init__(self, *replies: list[str], syntax: Any = None) -> None:
        self.replies = list(replies)
        self.seen: list[list[dict[str, Any]]] = []
        self.limits: list[int] = []
        if syntax is not None:
            self.tool_syntax = syntax

    def generate(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]], thinking: bool = True
    ) -> Iterator[str]:
        self.seen.append(messages)
        self.limits.append(self.answer_tokens)
        yield from self.replies[min(len(self.seen), len(self.replies)) - 1]


def _xml_parser(body: str, _tools: Any) -> dict[str, Any]:
    """Qwen3.5's own format: <function=name><parameter=key>value</parameter></function>."""
    shape = r"<function=(\w+)>\s*<parameter=(\w+)>(.*?)</parameter>\s*</function>"
    found = re.fullmatch(shape, body, re.S)
    if found is None:
        raise ValueError("unreadable")
    return {"name": found[1], "arguments": {found[2]: found[3].strip()}}


XML_TOOLS = ("<tool_call>", "</tool_call>", _xml_parser)
GOOD_XML = (
    "<tool_call><function=list_tasks><parameter=status>todo</parameter></function></tool_call>"
)


@pytest.mark.parametrize(
    ("syntax", "broken", "good", "said"),
    [
        # The case seen on 0.4.2: the turn ended inside the call, no closing tags.
        (
            XML_TOOLS,
            "볼게요.<tool_call><function=browser_type><parameter=text>QZX",
            GOOD_XML,
            "Your last reply ended in the middle of a call to browser_type: it is missing "
            "</parameter>, </function>, </tool_call>, and there is no tool named browser_type.",
        ),
        # Closed but unreadable: not cut off, so it does not say so.
        (
            XML_TOOLS,
            "볼게요.<tool_call><function=list_tasks>QZX</tool_call>",
            GOOD_XML,
            "Your last tool call (a call to list_tasks) could not be read: it is missing "
            "</function> before </tool_call>.",
        ),
        # The Hermes JSON way, cut off mid-arguments.
        (
            None,
            '볼게요.<tool_call>{"name": "list_tasks", "arguments": {"status": "to',
            '<tool_call>{"name": "list_tasks", "arguments": {"status": "todo"}}</tool_call>',
            'Your last reply ended in the middle of a call to list_tasks: it is missing ", }, }, '
            "</tool_call>.",
        ),
    ],
)
async def test_a_broken_tool_call_is_asked_for_again_never_shown_run_or_saved(
    syntax: Any, broken: str, good: str, said: str
) -> None:
    model = Replies(list(broken), [good], syntax=syntax)
    text, final = await collect(
        MlxChatLLM(MlxLocalRuntime(lambda _m: model), "m").stream([Msg("user", "할 일?")], [TOOL])
    )
    assert "<" not in text and "QZX" not in text and "to" not in text.replace("할", "")
    assert final.text == "볼게요."
    assert final.tool_calls == [ToolCall("call_0", "list_tasks", {"status": "todo"})]
    asked = model.seen[1]
    assert asked[-2] == {"role": "assistant", "content": "볼게요."}
    redo = asked[-1]
    assert redo["role"] == "user" and redo["content"].startswith(f"{said} Nothing ran.")
    # One right example (the offered tool), never the model's own broken text.
    assert redo["content"].endswith(
        '<tool_call>\n{"name": "list_tasks", "arguments": {}}\n</tool_call>'
    )
    assert "QZX" not in redo["content"] and '"to' not in redo["content"]


async def test_a_tool_call_cut_off_every_time_ends_the_turn_with_its_code() -> None:
    model = Replies(['<tool_call>{"name": "list_tasks"'])
    llm = MlxChatLLM(MlxLocalRuntime(lambda _m: model), "m")
    shown: list[str] = []
    with pytest.raises(LLMError, match=r"^tool_call_cut:"):
        async for event in llm.stream([Msg("user", "할 일?")], [TOOL]):
            assert not isinstance(event, Completion)  # nothing to run or save
            shown.append(event.text if isinstance(event, TextDelta) else "")
    assert len(model.seen) == 1 + runtime_module.TOOL_RETRIES
    assert "<" not in "".join(shown)


async def test_the_answer_limit_reaches_the_in_app_model() -> None:
    model = Replies(["ok"])
    llm = MlxChatLLM(MlxLocalRuntime(lambda _m: model), "m")
    assert llm.answer_tokens == runtime_module.ANSWER_TOKENS == 8192
    llm.answer_tokens = 2048
    await collect(llm.stream([Msg("user", "hi")], []))
    assert model.limits == [2048]


@pytest.mark.parametrize("ends", ["stopped while it reads", "stopped while it writes", "failed"])
async def test_nothing_holds_a_model_after_its_unload(ends: str) -> None:
    """The process list keeps ended jobs, and a job its error with every frame below it."""
    begun = threading.Event()

    class Model:
        stop: threading.Event | None = None
        memo: Any = None

        def generate(self, *_: Any, **__: Any) -> Iterator[str]:
            begun.set()
            if ends == "failed":
                raise ValueError("no memory left")
            if ends == "stopped while it writes":
                while True:
                    yield "음 "
            stop = self.stop
            assert stop is not None and stop.wait(5)

            def read() -> None:  # a frame keeps its function, and that what it closes over
                assert self.stop is stop
                runtime_module.prefill([1], lambda _chunk: None, stop)

            read()

    alive: list[weakref.ref[Model]] = []

    def load(_model_id: str) -> Model:
        model = Model()
        alive.append(weakref.ref(model))
        return model

    runtime = MlxLocalRuntime(load)
    jobs = JobSupervisor()
    job = jobs.start("Argos", collect(MlxChatLLM(runtime, "m").stream([Msg("user", "hi")], [])))
    assert await asyncio.to_thread(begun.wait, 5)
    if ends != "failed":
        jobs.cancel(job.id)
    await asyncio.wait([job.task])
    async with runtime.lock:  # the thread ended too
        pass
    assert job.status == ("failed" if ends == "failed" else "cancelled")
    runtime.unload()
    assert [ref() for ref in alive] == [None]


async def test_a_chat_is_sampled_and_a_side_call_is_not() -> None:
    picked: list[Sampling] = []

    class Model(Replies):
        sampling = GREEDY

        def generate(self, *args: Any, **kw: Any) -> Iterator[str]:
            picked.append(self.sampling)
            return super().generate(*args, **kw)

    model = Model(["ok"])
    runtime = MlxLocalRuntime(lambda _m: model)
    runtime.sampling = lambda _m, thinking, _p: Sampling(0.6 if thinking else 0.9)
    llm = MlxChatLLM(runtime, "m")
    await collect(llm.stream([Msg("user", "hi")], []))
    llm.thinking = True
    await collect(llm.stream([Msg("user", "hi")], []))
    llm.keep_prompt = False  # the weekly summary, dreaming
    await collect(llm.stream([Msg("user", "hi")], []))
    llm.greedy = True  # the router, a summary, a rewrite
    await collect(llm.stream([Msg("user", "hi")], []))
    assert picked == [Sampling(0.9), Sampling(0.6), Sampling(0.6), GREEDY]


def test_the_presence_penalty_counts_what_was_written_not_the_prompt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def make_sampler(*args: Any, **kw: Any) -> Any:
        return args, kw

    def make_logits_processors(**kw: Any) -> list[Any]:
        return [kw]

    class Logits:
        """One row of zeros, as far as `logits[:, ids] -= penalty` goes."""

        def __init__(self) -> None:
            self.row: dict[int, float] = {}

        def __getitem__(self, _key: Any) -> float:
            return 0.0

        def __setitem__(self, key: tuple[slice, list[int]], value: float) -> None:
            self.row |= dict.fromkeys(key[1], value)

    utils = SimpleNamespace(
        make_sampler=make_sampler, make_logits_processors=make_logits_processors
    )
    fakes = {"mlx_lm.sample_utils": utils}
    monkeypatch.setattr(runtime_module.importlib, "import_module", fakes.__getitem__)
    assert sampling_options(GREEDY, 0) == ({}, [])
    options, penalties = sampling_options(
        Sampling(0.7, 0.8, 20, presence_penalty=1.5, repetition_penalty=1.1), 2
    )
    assert options == {"sampler": ((0.7, 0.8, 0.0), {"top_k": 20})}
    assert penalties[0] == {"repetition_penalty": 1.1}
    for offset in (2, None):  # pictures: the prompt's length is known at the first call
        _, [presence] = sampling_options(Sampling(presence_penalty=1.5), offset)
        rows = [presence([7, 8, *wrote], Logits()).row for wrote in ([], [5], [5, 6, 5])]
        assert rows == [{}, {5: -1.5}, {5: -1.5, 6: -1.5}]


async def test_with_thinking_on_a_cut_off_call_after_the_reasoning_is_asked_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    replies = iter(
        [
            ("생각</think>\n\n볼게요 <tool_call>", '{"name": "list_tasks"'),
            ("다시</think>\n\n", '<tool_call>{"name": "list_tasks"}</tool_call>'),
        ]
    )
    limits: list[int] = []

    def stream_generate(_m: Any, _t: Any, _tokens: list[int], **kw: Any) -> Iterator[Any]:
        limits.append(kw["max_tokens"])
        yield from (SimpleNamespace(text=t) for t in next(replies))

    think = {"think_start": "<think>", "think_end": "</think>"}
    ids = {"think_start_tokens": (1,), "think_end_tokens": (2,)}

    def nothing(*_: Any) -> None:
        return None

    loaded = fake_mlx_lm(monkeypatch, stream_generate, has_thinking=True, **think, **ids)
    monkeypatch.setattr(runtime_module, "close_reasoning", nothing)
    llm = MlxChatLLM(MlxLocalRuntime(lambda _m: loaded), "m")
    apply_effort(llm, "on")
    llm.answer_tokens = 4000
    text, final = await collect(llm.stream([Msg("user", "할 일?")], [TOOL]))
    assert "생각" not in text and "<" not in text and final.text == "볼게요"
    assert [c.name for c in final.tool_calls] == ["list_tasks"]
    # The thinking budget comes on top of the answer's own limit.
    assert limits == [4000 + runtime_module.THINK_TOKENS + 2] * 2


TYPE_SPEC: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "browser_type",
        "description": "Type into the page",
        "parameters": {
            "type": "object",
            "properties": {
                "text": {"type": "string"},
                "mode": {"type": "string", "enum": ["append", "replace"]},
                "submit": {"type": "boolean"},
            },
            "required": ["text", "mode"],
        },
    },
}
LIST_SPEC: dict[str, Any] = {
    "type": "function",
    "function": {"name": "list_tasks", "parameters": {}},
}
PLACEHOLDERS = {"text": "...", "mode": "append"}


def mlx_syntax(kind: str) -> runtime_module.ToolSyntax:
    """A real mlx-lm tool format (mlx-lm is installed on Apple Silicon only)."""
    module = pytest.importorskip(f"mlx_lm.tool_parsers.{kind}")
    return (module.tool_call_start, module.tool_call_end, module.parse_tool_call)


@pytest.mark.parametrize("kind", ["json_tools", "qwen3_coder", "gemma4", "pythonic"])
def test_the_example_is_a_right_call_in_the_models_own_format(kind: str) -> None:
    syntax = mlx_syntax(kind)
    example = runtime_module.tool_example(syntax, [LIST_SPEC, TYPE_SPEC], "browser_type")
    answer, calls, problem = read_tool_calls(example, syntax, [LIST_SPEC, TYPE_SPEC])
    assert problem is None and answer == ""
    assert [(c.name, c.arguments) for c in calls] == [("browser_type", PLACEHOLDERS)]
    # A tool it made up: the example is an offered one.
    other = runtime_module.tool_example(syntax, [LIST_SPEC, TYPE_SPEC], "made_up")
    assert [c.name for c in read_tool_calls(other, syntax, [LIST_SPEC])[1]] == ["list_tasks"]


def test_without_a_known_format_the_example_is_json_in_the_models_own_tags() -> None:
    tags = ("<|tool_call>", "<tool_call|>", None)
    assert runtime_module.tool_example(tags, [TYPE_SPEC], None) == (
        '<|tool_call>\n{"name": "browser_type", "arguments": {"text": "...", "mode": "append"}}'
        "\n<tool_call|>"
    )
    assert runtime_module.tool_example(tags, [], None) == ""


@pytest.mark.parametrize(
    ("kind", "text", "said"),
    [
        (
            "qwen3_coder",
            "<tool_call>\n<function=browser_type>\n<parameter=text>\nQZX",
            "Your last reply ended in the middle of a call to browser_type: it is missing "
            "</parameter>, </function>, </tool_call>.",
        ),
        (
            "qwen3_coder",
            "<tool_call>\n<parameter=text>\nQZX\n</parameter>\n</tool_call>",
            "Your last tool call (a tool call) could not be read: it has no tool name.",
        ),
        (
            "gemma4",
            '<|tool_call>call:browser_type{text:<|"|>QZX',
            "Your last reply ended in the middle of a call to browser_type: it is missing "
            '<|"|>, }, <tool_call|>.',
        ),
        (
            "gemma4",
            "<|tool_call>call:browser_type{text:QZX there}<tool_call|>",
            "Your last tool call (a call to browser_type) could not be read: a value is not "
            "valid (Expecting value).",
        ),
        (
            "pythonic",
            '<|tool_call_start|>[browser_type(text="QZX"',
            "Your last reply ended in the middle of a call to browser_type: it is missing ), ], "
            "<|tool_call_end|>.",
        ),
        (
            "json_tools",
            '<tool_call>{"name": "open_app", "arguments": {}}<tool_call>',
            "Your last reply ended in the middle of a call to open_app: it is missing "
            "</tool_call>, and there is no tool named open_app.",
        ),
    ],
)
def test_the_retry_says_what_was_wrong_in_each_format(kind: str, text: str, said: str) -> None:
    syntax = mlx_syntax(kind)
    answer, calls, problem = read_tool_calls(f"볼게요. {text}", syntax, [TYPE_SPEC])
    assert (answer, calls) == ("볼게요.", [])
    assert problem is not None and problem[0] == said
    prompt = runtime_module.redo_prompt(problem, syntax, [TYPE_SPEC])
    assert prompt.startswith(f"{said} Nothing ran.") and "QZX" not in prompt
    assert prompt.endswith(runtime_module.tool_example(syntax, [TYPE_SPEC], problem[1]))


@pytest.mark.parametrize(
    ("text", "said"),
    [
        (
            '<tool_call>{"name": "browser_type", "arguments": {"text": hi}}</tool_call>',
            "Your last tool call (a call to browser_type) could not be read: invalid JSON "
            "arguments: Expecting value: line 1 column 48 (char 47).",
        ),
        (
            '<tool_call>{"arguments": {"text": "hi"}}</tool_call>',
            "Your last tool call (a tool call) could not be read: it has no tool name.",
        ),
    ],
)
def test_the_retry_names_an_unreadable_value_or_a_missing_name(text: str, said: str) -> None:
    """The Hermes JSON way (no mlx-lm format): runs everywhere."""
    problem = read_tool_calls(text, runtime_module.HERMES_TOOLS, [TYPE_SPEC])[2]
    assert problem is not None and problem[0] == said


def test_with_no_tools_offered_the_retry_asks_for_an_answer_without_one() -> None:
    problem = ("Your last reply ended in the middle of a tool call: it is missing }.", None)
    assert runtime_module.redo_prompt(problem, runtime_module.HERMES_TOOLS, []) == (
        f"{problem[0]} Nothing ran. No tools are offered here: answer without a tool."
    )


TASK_SPEC: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "create_task",
        "parameters": {
            "type": "object",
            "properties": {"title": {"type": "string"}, "due_at": {"type": "string"}},
            "required": ["title"],
        },
    },
}


@pytest.mark.parametrize(
    ("kind", "text"),
    [
        # The parser keeps the closed title and drops the open due_at.
        (
            "qwen3_coder",
            "<tool_call>\n<function=create_task>\n<parameter=title>\nA\n</parameter>\n"
            "<parameter=due_at>\n2026-12\n</function>\n</tool_call>",
        ),
        (
            "qwen3_coder",
            "<tool_call>\n<function=create_task>\n<parameter=title>\nA\n</parameter>\n"
            "</function>\n</parameter>\n</tool_call>",
        ),
        # The parser reads the first call and skips the cut-off second one.
        (
            "gemma4",
            '<|tool_call>call:create_task{title:<|"|>A<|"|>}call:create_task{title:<|"|>B'
            "<tool_call|>",
        ),
        ("gemma4", '<|tool_call>call:create_task{title:<|"|>A<|"|>}call:create_task<tool_call|>'),
        (
            "pythonic",
            '<|tool_call_start|>[create_task(title="A"), create_task(title=]<|tool_call_end|>',
        ),
        # A whole call, then a cut-off one: the whole one does not run either.
        (
            "json_tools",
            '<tool_call>{"name": "create_task", "arguments": {"title": "A"}}</tool_call>'
            '<tool_call>{"name": "create_task", "arguments": {"title": "B',
        ),
    ],
)
def test_any_unbalanced_call_markup_means_nothing_runs(kind: str, text: str) -> None:
    answer, calls, problem = read_tool_calls(f"볼게요. {text}", mlx_syntax(kind), [TASK_SPEC])
    assert (answer, calls) == ("볼게요.", []) and problem is not None


@pytest.mark.parametrize(
    ("kind", "text", "title"),
    [
        (
            "qwen3_coder",
            "<tool_call>\n<function=create_task>\n<parameter=title>\nuse <b>bold</b> (a\n"
            "</parameter>\n</function>\n</tool_call>",
            "use <b>bold</b> (a",
        ),
        (
            "gemma4",
            '<|tool_call>call:create_task{title:<|"|>say "hi" (call:x<|"|>}<tool_call|>',
            'say "hi" (call:x',
        ),
        (
            "json_tools",
            '<tool_call>{"name": "create_task", "arguments": {"title": "a (b] {\\""}}</tool_call>',
            'a (b] {"',
        ),
        ("pythonic", '<|tool_call_start|>[create_task(title="a (b]")]<|tool_call_end|>', "a (b]"),
    ],
)
def test_brackets_and_tags_inside_values_are_not_markup(kind: str, text: str, title: str) -> None:
    calls = read_tool_calls(text, mlx_syntax(kind), [TASK_SPEC])[1]
    assert [(c.name, c.arguments) for c in calls] == [("create_task", {"title": title})]


async def test_thinking_it_did_not_use_does_not_lengthen_the_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def stream_generate(_m: Any, _t: Any, _tokens: list[int], **kw: Any) -> Iterator[Any]:
        # A short reasoning, then an answer that would run on to the whole budget.
        pieces = ["짧게", "</think>", *("가" * kw["max_tokens"])]
        yield from (SimpleNamespace(text=t) for t in pieces[: kw["max_tokens"]])

    think = {"think_start": "<think>", "think_end": "</think>"}
    ids = {"think_start_tokens": (1,), "think_end_tokens": (2,)}

    def nothing(*_: Any) -> None:
        return None

    loaded = fake_mlx_lm(monkeypatch, stream_generate, has_thinking=True, **think, **ids)
    monkeypatch.setattr(runtime_module, "close_reasoning", nothing)
    llm = MlxChatLLM(MlxLocalRuntime(lambda _m: loaded), "m")
    apply_effort(llm, "on")
    llm.answer_tokens = 10
    text, final = await collect(llm.stream([Msg("user", "길게 써줘")], []))
    assert "짧게" not in text and final.text.count("가") <= 10


OWN_CALLS = {
    "json_tools": '<tool_call>{"name": "create_task", "arguments": {"title": "A"}}</tool_call>',
    "qwen3_coder": "<tool_call>\n<function=create_task>\n<parameter=title>\nA\n</parameter>\n"
    "</function>\n</tool_call>",
    "gemma4": '<|tool_call>call:create_task{title:<|"|>A<|"|>}<tool_call|>',
    "pythonic": '<|tool_call_start|>[create_task(title="A")]<|tool_call_end|>',
}
CREATE_TASK = ToolSpec("create_task", "Add", TASK_SPEC["function"]["parameters"])


@pytest.mark.parametrize("kind", [*OWN_CALLS])
@pytest.mark.parametrize(
    "shape",
    [
        "```xml\n{}\n```",
        "~~~xml\n{}\n~~~~",  # closed by a longer fence
        "```\n{}",  # never closed: code to the end
        "    {}",  # indented, after a blank line
        "- 목록\n\n  ```\n  {}\n  ```",
        "이렇게: `{}`",
        "이렇게: ``{}`` 써요.",
    ],
)
async def test_a_call_shown_as_code_is_text(kind: str, shape: str) -> None:
    call = OWN_CALLS[kind]
    if shape.startswith("    "):
        call = call.replace("\n", "\n    ")
    syntax = mlx_syntax(kind)
    shown = "예시예요.\n\n" + shape.format(call)
    assert read_tool_calls(shown, syntax, [TASK_SPEC]) == (shown.strip(), [], None)
    # Streamed whole, and a real call before the example still runs.
    model = Replies(list(f"\n{shown}"), syntax=syntax)
    llm = MlxChatLLM(MlxLocalRuntime(lambda _m: model), "m")
    text, final = await collect(llm.stream([Msg("user", "예시")], [CREATE_TASK]))
    assert text.strip() == final.text == shown and len(model.seen) == 1
    both = read_tool_calls(f"{OWN_CALLS[kind]}\n\n{shown}", syntax, [TASK_SPEC])
    assert len(both[1]) == 1 and both[2] is None


@pytest.mark.parametrize("kind", [*OWN_CALLS])
async def test_prose_that_names_the_models_own_tags_is_not_cut(kind: str) -> None:
    start, end, _ = syntax = mlx_syntax(kind)
    prose = f"저는 {start} 태그로 열고 {end} 태그로 닫아요. 끝."
    model = Replies(list(prose), syntax=syntax)
    llm = MlxChatLLM(MlxLocalRuntime(lambda _m: model), "m")
    text, final = await collect(llm.stream([Msg("user", "형식은?")], [CREATE_TASK]))
    assert text == final.text == prose and final.tool_calls == [] and len(model.seen) == 1
    # A tag alone on the last line is a call that was cut off there.
    assert read_tool_calls(f"네.\n{start}", syntax, [TASK_SPEC])[2] is not None


@pytest.mark.parametrize(
    ("args", "title"),
    [
        ("title='Meeting (draft'", "Meeting (draft"),
        ("title='say \"hi'", 'say "hi'),
        ('title="it\'s (ok"', "it's (ok"),
        ("title='it\\'s [ok'", "it's [ok"),
        ("title='끝 (draft]'", "끝 (draft]"),
        ('title="한 줄\\n(두 줄"', "한 줄\n(두 줄"),
    ],
)
def test_strings_the_pythonic_parser_reads_run(args: str, title: str) -> None:
    text = f"<|tool_call_start|>[create_task({args})]<|tool_call_end|>"
    _, calls, problem = read_tool_calls(text, mlx_syntax("pythonic"), [TASK_SPEC])
    assert problem is None and [c.arguments for c in calls] == [{"title": title}]


def test_json_names_and_nested_values_in_a_pythonic_call_run() -> None:
    text = "<|tool_call_start|>[a(x=true, y=[1, {'k': null}], z=-1), b()]<|tool_call_end|>"
    _, calls, problem = read_tool_calls(text, mlx_syntax("pythonic"), [TASK_SPEC])
    assert problem is None
    assert [c.arguments for c in calls] == [{"x": True, "y": [1, {"k": None}], "z": -1}, {}]


@pytest.mark.parametrize(
    "calls",
    [
        'create_task(title="A", due_at=)',
        'create_task(title="A"), create_task(title=)',
        'create_task(title="A", due_at)',  # the parser drops due_at
        'create_task(due_at, title="A")',
        'create_task(title="A)',  # the parser keeps the open quote in the value
        "create_task(title='A)",
        'create_task(title="A", due_at="2026)',
        "create_task(title=A)",
        'create_task(title="A"), create_ta',
    ],
)
def test_a_pythonic_block_that_is_not_whole_python_calls_does_not_run(calls: str) -> None:
    text = f"<|tool_call_start|>[{calls}]<|tool_call_end|>"
    _, read, problem = read_tool_calls(text, mlx_syntax("pythonic"), [TASK_SPEC])
    assert read == [] and problem is not None


def test_a_fence_in_a_calls_value_does_not_hide_the_next_call() -> None:
    call = OWN_CALLS["qwen3_coder"].replace("\nA\n", "\n```\nA\n")
    calls = read_tool_calls(f"{call}\n{call}", mlx_syntax("qwen3_coder"), [TASK_SPEC])[1]
    assert len(calls) == 2


@pytest.mark.parametrize(
    ("kind", "old", "new"),
    [
        # A cut-off argument or call the parser would drop, or an open string.
        ("qwen3_coder", "\n</function>", "\n<param\n</function>"),
        ("qwen3_coder", "\n</function>", "\n<parameter=due_at\n</function>"),
        ("qwen3_coder", "\n</function>", "\ndue_at\n</function>"),
        ("qwen3_coder", "\n</parameter>", ""),
        ("gemma4", "}<tool_call|>", "}ca<tool_call|>"),
        ("gemma4", "}<tool_call|>", ",due_at}<tool_call|>"),
        ("gemma4", 'A<|"|>', "A"),
        ("json_tools", '"A"}', '"A", "due_at"}'),
        ("json_tools", '"A"}', '"A}'),
    ],
)
def test_a_cut_off_argument_in_a_closed_block_does_not_run(kind: str, old: str, new: str) -> None:
    text = OWN_CALLS[kind].replace(old, new)
    assert text != OWN_CALLS[kind]
    _, calls, problem = read_tool_calls(text, mlx_syntax(kind), [TASK_SPEC])
    assert calls == [] and problem is not None


BEGUN = {
    "json_tools": ["{"],
    "qwen3_coder": ["<", "<function", "<function="],
    "gemma4": ["c", "ca", "call:"],
    "pythonic": ["["],
}


@pytest.mark.parametrize("kind", [*OWN_CALLS])
async def test_a_call_cut_off_at_its_start_stops_the_whole_one_before_it(kind: str) -> None:
    start, end, _ = syntax = mlx_syntax(kind)
    ends = [start[:1], start[:-1], start, f"{start}\n", *(start + b for b in BEGUN[kind])]
    ends += [start + b + end for b in BEGUN[kind]]
    for cut in ends:
        for gap in ("", "\n", "\n그리고 "):
            text = f"볼게요.\n{OWN_CALLS[kind]}{gap}{cut}"
            answer, calls, problem = read_tool_calls(text, syntax, [TASK_SPEC])
            assert (answer, calls) == ("볼게요.", []) and problem is not None, text
    # Through the stream: no part of either is shown, and the call written again runs once.
    model = Replies(list(f"볼게요.\n{OWN_CALLS[kind]}{start}"), [OWN_CALLS[kind]], syntax=syntax)
    llm = MlxChatLLM(MlxLocalRuntime(lambda _m: model), "m")
    text, final = await collect(llm.stream([Msg("user", "추가")], [CREATE_TASK]))
    assert text.strip() == final.text == "볼게요."
    assert [c.arguments for c in final.tool_calls] == [{"title": "A"}] and len(model.seen) == 2


def test_errors_that_cause_each_other_do_not_hang_an_unload() -> None:
    one, two = ValueError("one"), ValueError("two")
    one.__cause__, two.__cause__ = two, one
    try:
        raise one
    except ValueError:
        runtime_module._drop_traceback(one)  # pyright: ignore[reportPrivateUsage]
    assert one.__traceback__ is None
