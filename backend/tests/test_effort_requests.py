"""What a cloud or network model is sent for a step of thinking, and what happens when it
refuses one. No provider is reached: every answer here is written by the test."""

import json
from collections.abc import Callable, Iterator
from typing import Any

import httpx2
import pytest
from anthropic import AsyncAnthropic
from fakes import Factory, FakeLLM, answer
from fastapi.testclient import TestClient
from openai import AsyncOpenAI
from test_agents import API, post, provider, space, wait_run
from test_runtime import TOOL, _chunk, collect, sse  # pyright: ignore[reportPrivateUsage]

from argos.config import Settings
from argos.efforts import Efforts, apply_effort
from argos.main import create_app
from argos.models import ModelProvider
from argos.runtime import (
    AnthropicLLM,
    Completion,
    Effort,
    LLMError,
    MlxLocalRuntime,
    Msg,
    OpenAIChatLLM,
    ToolCall,
)

STREAM = {"content-type": "text/event-stream"}
Handler = Callable[[dict[str, Any]], httpx2.Response]


@pytest.fixture
def app_client(settings: Settings) -> Iterator[tuple[Any, TestClient]]:
    app = create_app(settings)
    with TestClient(app) as client:
        yield app, client


def http(handler: Handler, sent: list[dict[str, Any]]) -> httpx2.AsyncClient:
    def record(request: httpx2.Request) -> httpx2.Response:
        sent.append(json.loads(request.content))
        return handler(sent[-1])

    return httpx2.AsyncClient(transport=httpx2.MockTransport(record))


def openai(handler: Handler, sent: list[dict[str, Any]]) -> OpenAIChatLLM:
    client = AsyncOpenAI(api_key="k", base_url="http://test/v1", http_client=http(handler, sent))
    return OpenAIChatLLM(client, "m")


def said(text: str = "네", finish: str = "stop") -> httpx2.Response:
    last = _chunk({})
    last["choices"][0]["finish_reason"] = finish  # type: ignore[index]
    usage = _chunk(usage={"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8})
    return httpx2.Response(200, content=sse(_chunk({"content": text}), last, usage), headers=STREAM)


def refusal(text: str, status: int = 400) -> httpx2.Response:
    return httpx2.Response(status, json={"error": {"message": text, "type": "invalid"}})


def anthropic(
    model: str, handler: Handler, sent: list[dict[str, Any]], **more: Any
) -> AnthropicLLM:
    client = AsyncAnthropic(api_key="k", base_url="http://test", http_client=http(handler, sent))
    return AnthropicLLM(client, model, **more)


def message(*blocks: dict[str, Any], stop: str = "end_turn") -> httpx2.Response:
    """A whole answer as the Messages API streams it."""
    start: dict[str, Any] = {
        "id": "msg",
        "type": "message",
        "role": "assistant",
        "content": [],
        "model": "m",
        "stop_reason": None,
        "stop_sequence": None,
        "usage": {"input_tokens": 2, "output_tokens": 1},
    }
    events: list[dict[str, Any]] = [{"type": "message_start", "message": start}]
    for i, block in enumerate(blocks):
        empty, deltas = dict(block), list[dict[str, Any]]()
        if block["type"] == "text":
            empty["text"] = ""
            deltas = [{"type": "text_delta", "text": block["text"]}]
        elif block["type"] == "thinking":
            empty |= {"thinking": "", "signature": ""}
            deltas = [
                {"type": "thinking_delta", "thinking": block["thinking"]},
                {"type": "signature_delta", "signature": block["signature"]},
            ]
        elif block["type"] == "tool_use":
            empty["input"] = {}
            deltas = [{"type": "input_json_delta", "partial_json": json.dumps(block["input"])}]
        events.append({"type": "content_block_start", "index": i, "content_block": empty})
        events += [{"type": "content_block_delta", "index": i, "delta": d} for d in deltas]
        events.append({"type": "content_block_stop", "index": i})
    delta = {"stop_reason": stop, "stop_sequence": None}
    events.append({"type": "message_delta", "delta": delta, "usage": {"output_tokens": 7}})
    events.append({"type": "message_stop"})
    return httpx2.Response(200, content=sse(*events, named=True), headers=STREAM)


def of(kind: str, model: str, url: str | None = None) -> tuple[list[Effort], Effort | None]:
    row = ModelProvider(kind=kind, model_id=model, base_url=url)
    steps = Efforts(MlxLocalRuntime()).of(row, model)
    return steps.steps, steps.default


# Which steps are offered -------------------------------------------------------------------

FIVE = ["low", "medium", "high", "xhigh", "max"]
THREE = ["low", "medium", "high"]
GEMINI = "https://generativelanguage.googleapis.com/v1beta/openai/"


@pytest.mark.parametrize(
    ("kind", "model", "url", "steps", "default"),
    [
        ("anthropic", "claude-sonnet-5-6", None, FIVE, "medium"),
        ("anthropic", "claude-opus-5-6", None, FIVE, "medium"),
        ("anthropic", "claude-fable-5-2", None, FIVE, "high"),
        ("anthropic", "claude-haiku-5-5", None, ["off", *FIVE], "medium"),
        ("anthropic", "claude-opus-5", None, ["off", *FIVE], "high"),
        ("anthropic", "claude-opus-4-7", None, ["off", *FIVE], "off"),
        ("anthropic", "claude-sonnet-4-6", None, ["off", *THREE, "max"], "off"),
        ("anthropic", "claude-opus-4-5-20251101", None, ["off", *THREE], "off"),
        ("anthropic", "claude-haiku-4-5", None, [], None),
        ("anthropic", "claude-something-9", None, [], None),
        ("openai", "gpt-5.5", None, ["off", *THREE, "xhigh"], "medium"),
        ("openai", "gpt-5.1-2025-11-13", None, ["off", *THREE], "off"),
        ("openai", "gpt-6-sol", None, ["off"], "medium"),
        ("openai", "gpt-9", None, THREE, None),
        ("openai", "gpt-4o", None, [], None),
        ("openai", "models/gemini-4-carbon", GEMINI, THREE, "medium"),
        ("openai", "gemini-4-neon", GEMINI, [*THREE, "xhigh"], "high"),
        ("openai", "gemini-2.5-flash-lite", GEMINI, ["off", *THREE], "off"),
        ("openai", "gemini-2.0-flash", GEMINI, [], None),
        ("openai", "anything", "https://gateway.example.edu/v1", THREE, None),
        ("ollama", "qwen3", None, THREE, None),
    ],
)
def test_the_steps_of_a_model(
    kind: str, model: str, url: str | None, steps: list[str], default: str | None
) -> None:
    assert of(kind, model, url) == (steps, default)


def test_what_anthropic_says_of_a_model_counts_before_the_table(
    app_client: tuple[Any, TestClient],
) -> None:
    app, client = app_client
    yes, no = {"supported": True}, {"supported": False}
    levels = {"low": yes, "medium": yes, "high": yes, "max": no, "xhigh": None}
    types = {"adaptive": yes, "disabled": yes, "enabled": no, "between_tools": no}
    told: dict[str, Any] = {
        "claude-new-7": {
            "effort": {"supported": True, **levels},
            "thinking": {"supported": True, "types": types},
        },
        "claude-opus-5-6": {"effort": {"supported": False, **levels}},
        "claude-sonnet-5-6": {},
    }
    rows = [
        {
            "id": name,
            "display_name": name,
            "type": "model",
            "created_at": "2026-01-01T00:00:00Z",
            "capabilities": {"image_input": yes, **more},
        }
        for name, more in told.items()
    ]
    page = {"data": rows, "has_more": False, "first_id": None, "last_id": None}
    app.state.locality.transport = httpx2.MockTransport(lambda _: httpx2.Response(200, json=page))
    made = provider(client, "anthropic", "claude-opus-5-6", api_key="k")
    assert made["efforts"] == FIVE  # not asked yet
    listed = client.get(f"{API}/providers/{made['id']}/models").json()["models"]
    steps = {m["id"]: (m["efforts"], m["effort_default"]) for m in listed}
    assert steps["claude-new-7"] == (["off", *THREE], None)
    assert steps["claude-opus-5-6"] == ([], None)
    assert steps["claude-sonnet-5-6"] == (FIVE, "medium")  # nothing said: the table
    assert client.get(f"{API}/providers").json()[0]["efforts"] == []


def test_ollama_says_which_models_can_think(app_client: tuple[Any, TestClient]) -> None:
    app, client = app_client
    shows: dict[str, Any] = {
        "levels:1b": {"values": ["none", "low", "high"], "default": "high"},
        "switch:1b": {"values": [True, False], "default": True},
        "never:1b": {"values": [False]},
    }
    tags = [{"name": n, "capabilities": ["completion", "thinking"]} for n in shows]
    tags += [{"name": "plain:1b", "capabilities": ["completion"]}, {"name": "older:1b"}]

    def serve(request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/api/tags":
            return httpx2.Response(200, json={"models": tags})
        if request.url.path == "/api/show":
            name = json.loads(request.content)["model"]
            return httpx2.Response(200, json={"parameters": "", "thinking": shows.get(name)})
        return httpx2.Response(404)

    app.state.locality.transport = httpx2.MockTransport(serve)
    made = provider(client, "ollama", "levels:1b")

    def steps() -> dict[str, Any]:
        listed = client.get(f"{API}/providers/{made['id']}/models").json()["models"]
        return {m["id"]: (m["efforts"], m["effort_default"]) for m in listed}

    before = steps()
    assert before["plain:1b"] == ([], None)
    assert all(before[n] == (THREE, None) for n in ("levels:1b", "older:1b", "never:1b"))
    # The rest is said where its window is read: before a turn's first request.
    app.state.llm_factory = Factory(FakeLLM(*[answer("ok")] * 3))
    target = space(client, "work")
    for name in shows:
        extra = {"provider_id": made["id"], "model_id": name, "effort": "medium"}
        run = post(client, target["id"], "hi", **extra).json()["run"]
        decision = wait_run(client, run["id"])["router_decision_json"]
        assert (decision["effort"], decision["effort_refused"]) == (None, "medium"), name
    after = steps()
    assert after["levels:1b"] == (["off", "low", "high"], "high")
    assert after["switch:1b"] == (["off", "on"], "on")
    assert after["never:1b"] == ([], None)


# OpenAI-compatible servers and Ollama --------------------------------------------------------


@pytest.mark.parametrize(
    ("effort", "sent_as"), [("off", "none"), ("on", "high"), ("medium", "medium"), (None, None)]
)
async def test_the_step_goes_out_as_reasoning_effort(effort: Any, sent_as: str | None) -> None:
    sent: list[dict[str, Any]] = []
    llm = openai(lambda _: said(), sent)
    apply_effort(llm, effort)
    await collect(llm.stream([Msg("user", "a")], [TOOL]))
    assert [s.get("reasoning_effort") for s in sent] == [sent_as] and not llm.refused


@pytest.mark.parametrize("text", ["Unrecognized request argument: reasoning_effort", "Bad Request"])
async def test_a_refused_step_is_left_out_and_the_message_is_answered(text: str) -> None:
    sent: list[dict[str, Any]] = []
    llm = openai(lambda b: refusal(text) if "reasoning_effort" in b else said(), sent)
    apply_effort(llm, "high")
    shown, _ = await collect(llm.stream([Msg("user", "a")], [TOOL]))
    assert shown == "네" and llm.refused
    first, second = sent
    assert first.pop("reasoning_effort") == "high" and first == second
    await collect(llm.stream([Msg("user", "a")], [TOOL]))  # the next step of the same turn
    assert len(sent) == 3


async def test_a_refusal_for_another_reason_stays_one_and_teaches_nothing() -> None:
    sent: list[dict[str, Any]] = []
    for status, tries in ((400, 2), (401, 1), (404, 1)):
        sent.clear()
        llm = openai(lambda _, s=status: refusal("no", s), sent)
        apply_effort(llm, "high")
        with pytest.raises(LLMError):
            await collect(llm.stream([Msg("user", "a")], []))
        assert len(sent) == tries and not llm.refused


async def test_nothing_is_sent_again_once_text_has_come() -> None:
    sent: list[dict[str, Any]] = []
    broken = {"error": {"message": "reasoning_effort is not supported", "code": 400}}
    body = sse(_chunk({"content": "네, "}), broken)
    llm = openai(lambda _: httpx2.Response(200, content=body, headers=STREAM), sent)
    apply_effort(llm, "high")
    with pytest.raises(LLMError):
        await collect(llm.stream([Msg("user", "a")], []))
    assert len(sent) == 1


async def test_a_picture_is_kept_when_the_refusal_names_the_step() -> None:
    sent: list[dict[str, Any]] = []
    looked = [
        Msg("user", "화면"),
        Msg("assistant", "", [ToolCall("c", "browser_screenshot", {})]),
        Msg("tool", "{}", tool_call_id="c", images=["Zm9v"]),
    ]
    llm = openai(lambda b: refusal("no reasoning") if "reasoning_effort" in b else said(), sent)
    apply_effort(llm, "low")
    await collect(llm.stream(looked, []))
    assert len(sent) == 2 and "Zm9v" in json.dumps(sent[1])

    # A model that takes neither: first without the picture, then without the step too.
    sent.clear()
    llm = openai(
        lambda b: refusal("bad") if "Zm9v" in json.dumps(b) or "reasoning_effort" in b else said(),
        sent,
    )
    apply_effort(llm, "low")
    shown, _ = await collect(llm.stream(looked, []))
    assert shown == "네" and len(sent) == 3 and llm.refused


# Anthropic ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("model", "effort", "thinking", "level", "room"),
    [
        ("claude-sonnet-5-6", None, None, None, 16_000),
        ("claude-sonnet-5-6", "low", "adaptive", "low", 16_000),
        ("claude-sonnet-5-6", "max", "adaptive", "max", 64_000),
        ("claude-opus-5", None, None, None, 64_000),  # it thinks high by itself
        ("claude-opus-5", "off", "disabled", None, 16_000),
        ("claude-opus-4-6", "high", "adaptive", "high", 64_000),
        ("claude-opus-4-5", "high", None, "high", 64_000),  # no adaptive thinking there
        ("claude-haiku-4-5", None, None, None, 16_000),
    ],
)
async def test_what_anthropic_is_sent(
    model: str, effort: Any, thinking: str | None, level: str | None, room: int
) -> None:
    sent: list[dict[str, Any]] = []
    row = ModelProvider(kind="anthropic", model_id=model)
    steps = Efforts(MlxLocalRuntime()).of(row, model)
    llm = anthropic(model, lambda _: message({"type": "text", "text": "네"}), sent)
    apply_effort(llm, effort, steps)
    await collect(llm.stream([Msg("user", "a")], []))
    body = sent[0]
    assert body.get("thinking") == (thinking and {"type": thinking})  # never a budget
    assert body.get("output_config") == (level and {"effort": level})
    assert body["max_tokens"] == room
    own = anthropic(model, lambda _: message({"type": "text", "text": "네"}), sent, max_tokens=900)
    apply_effort(own, effort, steps)
    await collect(own.stream([Msg("user", "a")], []))
    assert sent[1]["max_tokens"] == 900  # the connection's own


async def test_anthropic_refuses_a_step_and_is_asked_without() -> None:
    sent: list[dict[str, Any]] = []

    def serve(body: dict[str, Any]) -> httpx2.Response:
        if "output_config" in body or "thinking" in body:
            text = "This model does not support the effort parameter."
            error = {"type": "invalid_request_error", "message": text}
            return httpx2.Response(400, json={"type": "error", "error": error})
        return message({"type": "text", "text": "네"})

    llm = anthropic("m", serve, sent)
    apply_effort(llm, "high", Efforts(MlxLocalRuntime()).of(ModelProvider(kind="anthropic"), "m"))
    shown, _ = await collect(llm.stream([Msg("user", "a")], []))
    assert shown == "네" and llm.refused
    assert [("output_config" in s, s["max_tokens"]) for s in sent] == [
        (True, 64_000),
        (False, 16_000),
    ]
    await collect(llm.stream([Msg("user", "a")], []))
    assert len(sent) == 3


async def test_thinking_blocks_go_back_as_they_came_within_a_tool_loop() -> None:
    sent: list[dict[str, Any]] = []
    blocks: list[dict[str, Any]] = [
        {"type": "thinking", "thinking": "먼저 본다", "signature": "sig-1"},
        {"type": "redacted_thinking", "data": "opaque"},
        {"type": "text", "text": "볼게요"},
        {"type": "tool_use", "id": "tu", "name": "list_tasks", "input": {"status": "todo"}},
    ]
    replies = iter([message(*blocks, stop="tool_use"), message({"type": "text", "text": "끝"})])
    llm = anthropic("claude-sonnet-5-6", lambda _: next(replies), sent)
    apply_effort(llm, "high")
    _, first = await collect(llm.stream([Msg("user", "a")], [TOOL]))
    turn = Msg("assistant", first.text, first.tool_calls, raw=first.raw)
    result = Msg("tool", "[]", tool_call_id="tu")
    await collect(llm.stream([Msg("user", "a"), turn, result], [TOOL]))
    assert sent[1]["messages"][1] == {"role": "assistant", "content": blocks}


# A whole turn ---------------------------------------------------------------------------------


def test_the_answer_says_that_a_step_was_not_taken_and_it_is_offered_no_more(
    app_client: tuple[Any, TestClient],
) -> None:
    app, client = app_client
    sent: list[dict[str, Any]] = []

    async def build(_provider: ModelProvider, _model: str) -> OpenAIChatLLM:
        return openai(lambda b: refusal("no") if "reasoning_effort" in b else said(), sent)

    app.state.llm_factory = build
    url = "https://gateway.example.edu/v1"
    made = provider(client, "openai", "old-model", base_url=url)
    assert made["efforts"] == THREE
    bot = {"name": "b", "display_name": "봇", "provider_id": made["id"], "model": "old-model"}
    client.post(f"{API}/bots", json=bot)
    target = space(client, "work")
    pick = {"provider_id": made["id"], "effort": "high"}
    for effort, refused, requests in (("high", "high", 2), (None, None, 1)):
        sent.clear()
        run = post(client, target["id"], "hi", **pick).json()["run"]
        assert run["router_decision_json"]["effort"] == effort  # known the second time
        done = wait_run(client, run["id"])
        assert done["status"] == "done" and len(sent) == requests
        decision = done["router_decision_json"]
        assert (decision["effort"], decision.get("effort_refused")) == (None, refused)
    assert client.get(f"{API}/providers").json()[0]["efforts"] == []
    assert client.get(f"{API}/bots").json()[0]["efforts"] == []
    # Another model of the connection is not blamed for it.
    client.patch(f"{API}/providers/{made['id']}", json={"model_id": "other"})
    assert client.get(f"{API}/providers").json()[0]["efforts"] == THREE


def test_a_turn_that_only_thought_says_so(app_client: tuple[Any, TestClient]) -> None:
    app, client = app_client
    spent = Completion("", input_tokens=10, output_tokens=64_000, cut=True)
    app.state.llm_factory = Factory(FakeLLM(spent))
    made = provider(client, "anthropic", "claude-opus-5-6", api_key="k")
    run = post(client, space(client, "w")["id"], "hi", provider_id=made["id"], effort="max").json()
    done = wait_run(client, run["run"]["id"])
    assert done["status"] == "error" and done["error_text"].startswith("no_room_to_answer:")
    assert done["output_tokens"] == 64_000  # it was paid for


async def test_both_kinds_say_when_the_length_was_used_up() -> None:
    _, cut = await collect(openai(lambda _: said("", "length"), []).stream([Msg("user", "a")], []))
    thought = {"type": "thinking", "thinking": "음", "signature": "s"}
    reply = message(thought, stop="max_tokens")
    llm = anthropic("m", lambda _: reply, [])
    _, also = await collect(llm.stream([Msg("user", "a")], []))
    assert cut.cut and also.cut and not also.text
