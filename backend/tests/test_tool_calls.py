"""Tool calls that go wrong: errors the model can fix, repeats, other models' syntax."""

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx2
import pytest
from anthropic import AsyncAnthropic
from fakes import Factory, FakeLLM, answer, call
from fastapi.testclient import TestClient
from openai import AsyncOpenAI
from test_agents import API, post, provider, set_router, space, wait_run
from test_browser import FakeDriver, Hooks, Script, make
from test_runtime import OWN_CALLS, TOOL, collect, mlx_syntax, sse

from argos import context_window, runtime, services
from argos.config import Settings
from argos.harness import REPEATED, Finished, check_call, run_loop, run_tool
from argos.main import create_app
from argos.models import Task
from argos.runtime import Completion, Msg, ToolCall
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


class NoLedger:
    """A database without a log: what these made-up tools give is in none."""

    async def __aenter__(self) -> "NoLedger":
        return self

    async def __aexit__(self, *_: object) -> None: ...
    async def scalar(self, _query: Any) -> None: ...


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
        return ToolDef(full, "", kind, AnyArgs, fn, repeat=True if name == "click" else None)

    registry = ToolRegistry([tool(n) for n in ("open", "read", "click", "create")])
    calls: list[ToolCall] = []
    for i, word in enumerate(script.split()):
        name, _, arg = word.partition(":")
        name = {"open": "browser_open"}.get(name, name)
        calls.append(ToolCall(str(i), name, {"a": arg} if arg else {}))
    ctx = ToolContext(None, None, "agent:argos", "s")  # type: ignore[arg-type]
    ctx.sessionmaker = NoLedger  # type: ignore[assignment]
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
        # An equal item is never made again.
        ("create:x " * 5, {"create:x": [{"id": str(i), "title": "x"} for i in range(5)]}, 1),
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


def test_a_completed_write_is_not_run_again_in_its_turn() -> None:
    made = {f"create:{x}": {"id": x, "title": x, "text": x * 6_000} for x in "ABCD"}
    # Its result was left out for room; the model asks for it again all the same.
    count, _, told = play("create:A create:B create:C create:D create:A", made, room=5_000)
    assert count == 4
    again = (
        json.loads(told[-1].partition(context_window.CUT)[0] + '"}}')
        if (context_window.CUT in told[-1])
        else json.loads(told[-1].partition(context_window.NOTE)[0])
    )
    assert "already ran in this turn" in again["already_done"]
    assert play("create:A", made)[0] == 1  # the next turn is a new run
    # One that failed may be tried again.
    count, _, _ = play("create:A create:A", {"create:A": [{"error": "busy"}, {"id": "1"}]})
    assert count == 2


@pytest.fixture
def desk(settings: Settings) -> Iterator[tuple[Any, TestClient]]:
    app = create_app(settings)
    with TestClient(app) as client:
        yield app, client


def test_the_same_task_twice_in_one_turn_is_one_row(desk: tuple[Any, TestClient]) -> None:
    app, client = desk
    provider(client, "ollama", "qwen3")
    set_router(client, adapter="rule")
    work = space(client, "work")["id"]
    first = call("create_task", {"title": "우유", "due_at": "2027-01-02T09:00:00+09:00"})
    # Written another way, the same call.
    same = call(
        "create_task",
        {"title": "우유", "due_at": "2027-01-02 00:00Z", "notes": None, "space_id": work},
    )
    card = call("ask_decision", {"question": "어디서?", "options": ["마트", "시장"]})
    llm = FakeLLM(first, same, card, card, answer("했어요"), first, answer("또 했어요"))
    app.state.llm_factory = Factory(llm)

    def titles() -> list[str]:
        return [t["title"] for t in client.get(f"{API}/tasks").json()]

    for body, count in (("우유 추가", 1), ("하나 더", 2)):
        run = wait_run(client, post(client, work, body).json()["run"]["id"])
        assert run["status"] == "done", run["error_text"]
        assert titles() == ["우유"] * count
    assert len(client.get(f"{API}/approvals").json()) == 1


def test_what_the_user_took_back_during_the_turn_is_made_again(
    desk: tuple[Any, TestClient],
) -> None:
    app, client = desk
    ctx = ToolContext(
        app.state.sessionmaker, app.state.hub, "agent:argos", space(client, "work")["id"]
    )
    hooks = Hooks()

    class Model(Script):
        async def stream(self, messages: list[Msg], tools: Any) -> Any:
            if len(self.calls) == 1:  # the user deletes the first while the model thinks
                async with ctx.sessionmaker() as session:
                    await services.delete(session, ctx.hub, Task, hooks.results[0]["id"], "user")
            turn: Any = super().stream(messages, tools)
            async for event in turn:
                yield event

    model: Any = Model(*(ToolCall(n, "create_task", {"title": "우유"}) for n in "12"))

    async def work() -> None:
        await run_loop(model, [], core_tools(), ctx, "full_auto", hooks)

    assert client.portal is not None
    client.portal.call(work)
    assert "already_done" not in hooks.results[1]
    assert [t["title"] for t in client.get(f"{API}/tasks").json()] == ["우유"]


def test_a_repeat_is_told_by_what_the_call_did_and_whether_it_still_stands(
    desk: tuple[Any, TestClient],
) -> None:
    app, client = desk
    here, other = space(client, "work")["id"], space(client, "home")["id"]
    ctx = ToolContext(app.state.sessionmaker, app.state.hub, "agent:argos", here)
    finished, tools = Finished(), core_tools()

    def do(name: str, **args: Any) -> str | None:
        """The item it ran on, or None when it was held back as a repeat."""
        tool, made = tools.get(name), ToolCall("1", name, args)
        assert tool is not None

        async def work() -> Any:
            if await finished.find(made, tool, ctx) is not None:
                return None
            output = await run_tool(tool, made, ctx)
            await finished.add(made, tool, ctx, output)
            assert "error" not in output, output
            return output.get("id") or output["deleted"]

        assert client.portal is not None
        return client.portal.call(work)

    def undo(item: str) -> None:
        log = client.get(f"{API}/events-log").json()
        entry = max((e for e in log if e["object_id"] == item), key=lambda e: e["seq"])
        assert client.post(f"{API}/events-log/{entry['id']}/undo").status_code == 200

    # The space left out is the current one; a time is a moment, not its text.
    nine = {"title": "회의", "starts_at": "2027-01-02T09:00:00+09:00"}
    meeting = do("create_event", **nine)
    assert meeting
    assert do("create_event", **nine, space_id=here) is None
    assert do("create_event", title="회의", starts_at="2027-01-02T00:00:00Z") is None
    assert do("create_event", **nine, space_id=other)
    task = do("create_task", title="우유", space_id=here)
    assert task and do("create_task", title="우유", status="todo", priority=None) is None
    # For a memory, no space means everywhere: not the same.
    assert do("remember", content="커피를 좋아한다") and do(
        "remember", content="커피를 좋아한다", space_id=here
    )

    # Undone or deleted since, by anyone: it is not "already done".
    undo(meeting)
    again = do("create_event", **nine)
    assert again and do("create_event", **nine, space_id=here) is None
    assert client.delete(f"{API}/events/{again}").status_code == 204
    assert do("create_event", **nine)
    # One the user only changed is still there.
    client.patch(f"{API}/tasks/{task}", json={"title": "두유"})
    assert do("create_task", title="우유") is None

    # An update set back after another one, and one the user undid.
    done = {"task_id": task, "status": "done"}
    assert do("update_task", **done) and do("update_task", **done) is None
    assert do("update_task", task_id=task, status="todo") and do("update_task", **done)
    undo(task)
    assert do("update_task", **done) and do("update_task", **done) is None

    # A delete the user undid, and what was deleted made again.
    assert do("delete_task", id=task) and do("delete_task", id=task) is None
    undo(task)
    assert do("delete_task", id=task) and do("create_task", title="우유")


def test_a_corrected_call_runs_and_the_same_wrong_one_is_stopped(tmp_path: Path) -> None:
    browser = make(tmp_path, FakeDriver())
    asyncio.run(browser.use("r", "open", FakeDriver.snapshot, space_id="s", opens=True))  # type: ignore[arg-type]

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


# An answer beside a memory call -----------------------------------------------------------

FULL = "분리수거는 화요일과 금요일 저녁이에요."
SAVED = "3동에 사신다는 것도 기억해 둘게요."


def step(text: str, *names: str, thoughts: str = "") -> Completion:
    """One step of a model: a call's argument is new each time, unless its name ends in !."""
    calls = [
        ToolCall(f"{text}{i}", n.strip("!"), {"a": "" if n.endswith("!") else f"{text}{i}"})
        for i, n in enumerate(names)
    ]
    return Completion(text, calls, thoughts=thoughts)


@pytest.mark.parametrize(
    ("steps", "text", "thoughts"),
    [
        # The answer stays, and what comes after it follows, each with its thoughts.
        ([step(FULL, "remember", thoughts="a"), step(SAVED, thoughts="b")],
         f"{FULL}\n\n{SAVED}", "a\n\nb"),
        ([step(FULL, "remember", "remember"), step("")], FULL, ""),
        ([step(FULL, "remember", thoughts="a"), step("", thoughts="b")], FULL, "a"),
        # Written again: once, with the thoughts behind the one that is shown.
        ([step(FULL, "remember", thoughts="a"), step(f"{FULL}\n{SAVED}", thoughts="b")],
         f"{FULL}\n{SAVED}", "b"),
        ([step(f"{FULL}  {SAVED}", "remember", thoughts="a"), step(SAVED, thoughts="b")],
         f"{FULL}  {SAVED}", "a"),
        # A note on the way to the answer is not part of it, whatever else is called with it.
        ([step("찾아볼게요.", "read", thoughts="a"), step(FULL, thoughts="b")], FULL, "b"),
        ([step("찾아볼게요.", "read", "remember"), step(FULL)], FULL, ""),
        ([step("찾아볼게요.", "read"), step(FULL, "remember"), step("더 볼게요.", "read"),
          step(SAVED)], f"{FULL}\n\n{SAVED}", ""),
        # The other ways out: the same call again and again, and no steps left.
        ([step(FULL, "remember!")] * 9, FULL + REPEATED.format(name="remember"), ""),
        ([step(FULL, "remember"), *[step("", "read!")] * 9],
         FULL + REPEATED.format(name="read"), ""),
        ([step(FULL, "remember"), step(SAVED, "remember")],
         f"{FULL}\n\n{SAVED}\n\n(도구 단계 한도에 도달해 멈췄습니다.)", ""),
    ],
)  # fmt: skip
def test_an_answer_written_beside_a_memory_call_is_kept(
    steps: list[Completion], text: str, thoughts: str
) -> None:
    async def fn(_ctx: Any, _args: Any) -> Any:
        return {"ok": True}

    tools = [
        ToolDef("read", "", "read", AnyArgs, fn),
        ToolDef("remember", "", "write", AnyArgs, fn),
    ]
    ctx = ToolContext(None, None, "agent:argos", "s")  # type: ignore[arg-type]
    ctx.sessionmaker = NoLedger  # type: ignore[assignment]
    result = asyncio.run(
        run_loop(FakeLLM(*steps), [], ToolRegistry(tools), ctx, "full_auto", Hooks(), len(steps))
    )
    assert (result.text, result.thoughts) == (text, thoughts)


@pytest.mark.parametrize("approve", [True, False, None])
def test_the_screen_ends_with_the_answer_that_is_saved(
    desk: tuple[Any, TestClient], approve: bool | None
) -> None:
    """Also when saving a memory waited for the user (`approve`)."""
    app, client = desk
    provider(client, "ollama", "qwen3")
    set_router(client, adapter="rule")
    target = space(client, "home")["id"]
    look = call("recall", {"query": "주소"})
    look.text = "찾아볼게요."
    save = call("remember", {"content": "3동에 산다"})
    save.text = FULL
    app.state.llm_factory = Factory(FakeLLM(look, save, answer(SAVED)))
    if approve is not None:
        client.patch(f"{API}/spaces/{target}", json={"permission_mode": "ask"})
    shown = ""
    with client.websocket_connect("/ws") as ws:
        run = post(client, target, "분리수거 언제야? 난 3동 살아").json()["run"]["id"]
        if approve is not None:
            wait_run(client, run, "waiting_approval")
            asked = client.get(f"{API}/approvals").json()[0]["id"]
            sent = client.post(f"{API}/approvals/{asked}/resolve", json={"approve": approve})
            assert sent.status_code == 200, sent.text
        while (event := ws.receive_json())["type"] != "agent.done":
            if event["type"] == "agent.token":
                shown += event["text"]
            elif event["type"] == "agent.text":
                shown = event["text"]
    saved = client.get(f"{API}/spaces/{target}/messages").json()[-1]["body"]
    assert shown == saved == f"{FULL}\n\n{SAVED}"
