"""Tool calls that go wrong: errors the model can fix, repeats, other models' syntax."""

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx2
import pytest
from anthropic import AsyncAnthropic
from openai import AsyncOpenAI
from test_browser import FakeDriver, Hooks, Script, make
from test_runtime import OWN_CALLS, TOOL, collect, mlx_syntax, sse

from argos import context_window, runtime
from argos.harness import check_call, run_loop
from argos.runtime import Msg, ToolCall
from argos.tools import NoArgs, ToolContext, ToolDef, ToolRegistry, core_tools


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


def test_arguments_a_tool_does_not_take_are_named_before_it_runs() -> None:
    url = "https://a.example/?key=sk-abcdefgh12345678"
    assert wrong("browser_read", {"url": url}) == [
        "not arguments of browser_read: url (it takes: whole)",
        "browser_read works on the page already open: open a url with browser_open",
    ]
    # Argos fills in `target` itself, so the model is not told of it.
    assert wrong("browser_click", {"ref": "e1", "x": 3}) == [
        "not arguments of browser_click: x (it takes: ref)"
    ]
    assert wrong("list_spaces", {"all": False})[0].endswith("(it takes: none)")


@pytest.mark.parametrize("empty", [None, "", " ", [], {}])
def test_an_empty_extra_argument_does_no_harm(empty: Any) -> None:
    tool = core_tools().get("browser_read")
    assert tool and check_call(tool, ToolCall("1", "browser_read", {"url": empty})) is None


def test_argoss_own_label_is_not_an_unknown_argument() -> None:
    tool = core_tools().get("browser_click")
    call = ToolCall("1", "browser_click", {"ref": "e1", "target": "보내기"})
    assert tool and check_call(tool, call) is None


@pytest.mark.parametrize("kind", [*OWN_CALLS])
def test_a_right_call_in_each_syntax_has_no_unknown_arguments(kind: str) -> None:
    syntax = mlx_syntax(kind)
    for tool in core_tools().tools.values():
        params = tool.spec().parameters
        spec = {"function": {"name": tool.name, "parameters": params}}
        required = params.get("required") or list(params.get("properties", {}))[:1]
        text = runtime.tool_example(syntax, [spec], tool.name)
        _, calls, problem = runtime.read_tool_calls(text, syntax, [spec])
        assert problem is None and sorted(calls[0].arguments) == sorted(required)
        assert "not arguments of" not in str(check_call(tool, calls[0]))


# Repeats ---------------------------------------------------------------------------------


class AnyArgs(NoArgs, extra="allow"):
    pass


def play(
    script: str, results: dict[str, Any], room: int | None = None
) -> tuple[int, str, list[str]]:
    """Runs calls written as "open:A read click:e1"; `results`: what each gives, a list for
    one after the other. How many ran, the answer, and what the model was told."""
    ran: list[str] = []

    def tool(name: str) -> ToolDef:
        async def fn(_ctx: Any, args: AnyArgs) -> Any:
            word = ":".join([name, *(args.model_extra or {}).values()])
            ran.append(word)
            given = results.get(word, {"error": "it failed"})
            return given.pop(0) if isinstance(given, list) else given  # pyright: ignore[reportUnknownVariableType, reportUnknownMemberType]

        full = {"open": "browser_open"}.get(name, name)
        kind = "write" if name in ("click", "create") else "read"
        return ToolDef(full, "", kind, AnyArgs, fn)

    registry = ToolRegistry([tool(n) for n in ("open", "read", "click", "create")])
    calls: list[ToolCall] = []
    for i, word in enumerate(script.split()):
        name, _, arg = word.partition(":")
        name = {"open": "browser_open"}.get(name, name)
        calls.append(ToolCall(str(i), name, {"a": arg} if arg else {}))
    ctx = ToolContext(None, None, "agent:argos", "s")  # type: ignore[arg-type]
    messages: list[Msg] = []
    model: Any = Script(*calls)
    result = asyncio.run(
        run_loop(model, messages, registry, ctx, "full_auto", Hooks(), prompt_tokens=room)
    )  # type: ignore[arg-type]
    return len(ran), result.text, [m.content for m in messages if m.role == "tool"]


OPENED = {f"open:{x}": {"page": x} for x in "ABCDEF"}


@pytest.mark.parametrize(
    ("script", "results", "ran"),
    [
        ("read read read read", {"read": {"page": "x"}}, 3),
        # The same failing click, with a page that never reads the same in between.
        ("click:e1 read " * 6, {"read": [{"page": i} for i in range(9)]}, 6),
        # Ten opens for four addresses: over and over the same round.
        ("open:A open:B open:C open:D " * 3, OPENED, 9),
        ("open:A open:B " * 5, OPENED, 7),
        # Equal items made again: only their ids differ.
        ("create:x " * 5, {"create:x": [{"id": str(i), "title": "x"} for i in range(5)]}, 3),
    ],
)
def test_a_run_that_repeats_itself_is_told_and_stopped(
    script: str, results: dict[str, Any], ran: int
) -> None:
    count, text, told = play(script, results)
    assert count == ran and "되풀이해 멈췄어요" in text
    assert any("this exact call has now" in t for t in told)


@pytest.mark.parametrize(
    ("script", "results"),
    [
        # Reading again after each action changed the page, by the same "next" button.
        (
            "click:next read " * 6,
            {
                "click:next": [{"page": i} for i in range(6)],
                "read": [{"page": i} for i in range(6)],
            },
        ),
        # Back to the list between new pages.
        ("open:A open:B open:A open:C open:A open:D open:A open:E open:A open:F", OPENED),
        # A retry after an error that says to retry.
        (
            "click:e1 read click:e1 read click:e1",
            {
                "read": {"page": "x"},
                "click:e1": [{"error": "read again"}, {"error": "read again"}, {"page": "y"}],
            },
        ),
        # The same ref on another page is another button.
        ("click:e1 click:e1 open:B click:e1 click:e1 open:C click:e1", OPENED),
        ("read read read", {"read": {"page": "x"}}),
    ],
)
def test_useful_repeats_are_not_stopped(script: str, results: dict[str, Any]) -> None:
    count, text, _ = play(script, results)
    assert count == len(script.split()) and text == ""


def test_reading_again_what_was_left_out_for_room_is_no_repeat() -> None:
    pages = {f"read:{x}": {"page": x, "text": x * 6_000} for x in "ABCDEF"}
    # In room for two pages, five others push the first one out: opening it again is new.
    count, text, told = play("read:A read:B read:C read:D read:A", pages, room=5_000)
    assert count == 5 and text == "" and told[0] == context_window.STUB
    assert "this exact call" not in told[-1]
    # With everything still in view it is one.
    assert "this exact call" in play("read:A read:B read:C read:D read:A", pages)[2][-1]
    # Two pages that never fit together do not go on for ever.
    count, text, _ = play("read:A read:B " * 25, pages, room=3_000)
    assert count < 20 and "되풀이해 멈췄어요" in text


def test_a_write_left_out_for_room_is_not_invited_again() -> None:
    made = {f"create:{x}": {"title": x, "text": x * 6_000} for x in "ABCD"}
    _, _, told = play("create:A create:B create:C create:D", made, room=5_000)
    assert told[0] == context_window.STUB_DONE and "do not repeat it" in told[0]


def test_a_corrected_call_runs_and_the_same_wrong_one_is_stopped(tmp_path: Path) -> None:
    browser = make(tmp_path, FakeDriver())

    def browse(*arguments: dict[str, Any]) -> tuple[Any, list[Any]]:
        ctx = ToolContext(None, None, "agent:argos", "s", browser=browser)  # type: ignore[arg-type]
        hooks = Hooks()
        calls = [ToolCall(str(i), "browser_read", a) for i, a in enumerate(arguments)]
        model: Any = Script(*calls)
        result = asyncio.run(run_loop(model, [], core_tools(), ctx, "ask", hooks))  # type: ignore[arg-type]
        return result, hooks.results

    bad = {"url": "https://a.example"}
    result, results = browse(bad, bad, {}, {"whole": True})
    assert [("error" in r) for r in results] == [True, True, False, False] and result.text == ""
    result, results = browse(bad, bad, bad, bad)
    assert len(results) == 3 and "되풀이해 멈췄어요" in result.text
