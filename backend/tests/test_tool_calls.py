"""Tool calls that go wrong: errors the model can fix, repeats, other models' syntax."""

import asyncio
import json
from typing import Any

import httpx2
import pytest
from anthropic import AsyncAnthropic
from openai import AsyncOpenAI
from test_browser import Hooks, Script
from test_runtime import TOOL, collect, mlx_syntax, sse

from argos import runtime
from argos.harness import check_call, run_loop
from argos.runtime import Msg, ToolCall
from argos.tools import ToolContext, core_tools


def run(*calls: ToolCall, cloud: bool = False, registry: Any = None) -> tuple[Any, Hooks, Any]:
    ctx = ToolContext(None, None, "agent:argos", "s", cloud=cloud)  # type: ignore[arg-type]
    hooks, messages = Hooks(), list[Msg]()
    tools = registry or core_tools()
    result = asyncio.run(run_loop(Script(*calls), messages, tools, ctx, "ask", hooks))  # type: ignore[arg-type]
    return result, hooks, messages


# Errors the model can fix ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "close"),
    [
        ("creat_task", "create_task"),
        ("createTask", "create_task"),
        ("functions.create_task", "create_task"),
        ("send_email", None),
    ],
)
def test_an_unknown_tool_is_told_the_closest_one(name: str, close: str | None) -> None:
    error = run(ToolCall("1", name, {}))[1].results[0]["error"]
    assert error == f"unknown tool {name}" + (f": did you mean {close}?" if close else "")


def test_a_cloud_run_is_never_told_of_a_local_only_tool() -> None:
    assert "os_context" in run(ToolCall("1", "os_contxt", {}))[1].results[0]["error"]
    error = run(ToolCall("1", "os_contxt", {}), cloud=True)[1].results[0]["error"]
    assert error == "unknown tool os_contxt"


def wrong(name: str, args: dict[str, Any]) -> list[str]:
    tool = core_tools().get(name)
    assert tool is not None
    problem = check_call(tool, ToolCall("1", name, args))
    assert problem is not None and problem["error"] == "invalid arguments"
    return problem["details"]


def test_invalid_arguments_are_one_line_a_field_with_what_was_received() -> None:
    lines = wrong("create_task", {"titel": "x", "due_at": "내일" + "a" * 200, "priority": "high"})
    by_name = {line.split(":")[0]: line for line in lines}
    assert by_name["title"] == "title: required but not given"
    assert 'received "내일aaa' in by_name["due_at"] and len(by_name["due_at"]) < 300
    assert 'received "high"' in by_name["priority"]
    assert "titel (it takes: " in by_name["not arguments of create_task"]
    options = wrong("ask_decision", {"question": "q", "options": ["a", ""]})
    assert len(options) == 1 and options[0].startswith("options.1: ")


def test_secrets_are_not_echoed() -> None:
    lines = wrong("browser_type", {"ref": "e1", "text": 4821})
    assert lines == [
        "text: Input should be a valid string; received a value of type int (not repeated here)"
    ]
    for value in ({"password": "hunter2"}, "sk-abcdefgh12345678", "Bearer abc"):
        assert "not repeated" in (line := wrong("create_task", {"title": "t", "due_at": value})[0])
        assert json.dumps(value) not in line
    # A missing argument does not bring the others with it.
    assert "hunter2" not in str(wrong("browser_type", {"text": "hunter2"}))


def test_a_call_that_cannot_run_is_not_put_to_the_user() -> None:
    _, hooks, _ = run(ToolCall("1", "delete_task", {}))
    assert hooks.asked == [] and hooks.results[0]["error"] == "invalid arguments"


@pytest.mark.parametrize(
    ("raw", "value"),
    [
        ('{"title": "A, }", "tags": ["x", ],\n}', {"title": "A, }", "tags": ["x"]}),
        ('{"title": "한\n줄\t"}', {"title": "한\n줄\t"}),
    ],
)
def test_small_json_slips_are_read(raw: str, value: dict[str, Any]) -> None:
    assert runtime._parse_args(raw) == (value, None)  # pyright: ignore[reportPrivateUsage]
    text = f'<tool_call>{{"name": "create_task", "arguments": {raw},}}</tool_call>'
    _, calls, problem = runtime.read_tool_calls(text, runtime.HERMES_TOOLS, [])
    assert problem is None and calls[0].arguments == value


@pytest.mark.parametrize(
    "raw", ['{"title": "A",', '{"title": "A', '{"title": "A"', '{"tags": [,]}', '{"a": 1,, }']
)
def test_a_cut_off_or_damaged_call_is_not_repaired(raw: str) -> None:
    args, error = runtime._parse_args(raw)  # pyright: ignore[reportPrivateUsage]
    assert args == {} and error is not None


def test_a_trailing_comma_in_a_gemma_call_is_read() -> None:
    text = '<|tool_call>call:create_task{title:<|"|>A, }<|"|>,}<tool_call|>'
    _, calls, problem = runtime.read_tool_calls(text, mlx_syntax("gemma4"), [])
    assert problem is None and calls[0].arguments == {"title": "A, }"}


def transport(body: bytes) -> httpx2.AsyncClient:
    headers = {"content-type": "text/event-stream"}
    reply = httpx2.Response(200, content=body, headers=headers)
    return httpx2.AsyncClient(transport=httpx2.MockTransport(lambda _r: reply))


@pytest.mark.parametrize("arguments", ["", '{"status": "to'])
async def test_a_call_cut_off_at_the_length_limit_does_not_run(arguments: str) -> None:
    call: dict[str, Any] = {"index": 0, "id": "c", "type": "function"}
    call["function"] = {"name": "list_tasks", "arguments": arguments}
    chunk: dict[str, Any] = {"id": "c", "object": "chat.completion.chunk", "created": 1}
    choice = {"index": 0, "delta": {"tool_calls": [call]}, "finish_reason": "length"}
    body = sse({**chunk, "model": "m", "choices": [choice]})
    client = AsyncOpenAI(api_key="k", base_url="http://test/v1", http_client=transport(body))
    _, final = await collect(runtime.OpenAIChatLLM(client, "m").stream([Msg("user", "x")], [TOOL]))
    assert final.tool_calls[0].error == runtime.CALL_CUT


async def test_a_cut_off_anthropic_call_the_sdk_closed_does_not_run() -> None:
    usage = {"input_tokens": 1, "output_tokens": 1}
    message: dict[str, Any] = {
        "id": "m",
        "type": "message",
        "role": "assistant",
        "content": [],
        "model": "m",
    }
    tool: dict[str, Any] = {"type": "tool_use", "id": "t", "name": "create_task", "input": {}}
    part = {"type": "input_json_delta", "partial_json": '{"title": "A", "notes": "잘'}
    body = sse(
        {"type": "message_start", "message": {**message, "stop_reason": None, "usage": usage}},
        {"type": "content_block_start", "index": 0, "content_block": tool},
        {"type": "content_block_delta", "index": 0, "delta": part},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": "max_tokens"}, "usage": usage},
        {"type": "message_stop"},
        named=True,
    )
    client = AsyncAnthropic(api_key="k", base_url="http://test", http_client=transport(body))
    _, final = await collect(runtime.AnthropicLLM(client, "m").stream([Msg("user", "x")], [TOOL]))
    assert final.tool_calls[0].error == runtime.CALL_CUT
