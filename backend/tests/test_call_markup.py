"""Raw tool-call markup: another model's syntax is a broken call, code that shows one is
text, and saved answers that hold one are told as what happened."""

import json
from typing import Any

import pytest
from fakes import Factory, FakeLLM, answer
from sqlalchemy import select
from test_agents import API, post, provider, set_router, space, wait_run
from test_images import app_client  # noqa: F401  # pyright: ignore[reportUnusedImport]
from test_runtime import TASK_SPEC, Replies, collect, mlx_syntax

from argos.call_markup import plain, safe_length, spans
from argos.models import AgentRunStep, Message
from argos.runtime import (
    HERMES_TOOLS,
    LLMError,
    MlxChatLLM,
    MlxLocalRuntime,
    Msg,
    ToolSpec,
    read_tool_calls,
)

QWEN = "<function=create_task>\n<parameter=title>\nQZX\n</parameter>\n</function>"
WRITTEN = {
    "json": '<tool_call>{"name": "create_task", "arguments": {"title": "QZX"}}</tool_call>',
    "qwen3_coder": f"<tool_call>\n{QWEN}\n</tool_call>",
    "gemma4": '<|tool_call>call:create_task{title:<|"|>QZX<|"|>}<tool_call|>',
    "pythonic": '<|tool_call_start|>[create_task(title="QZX")]<|tool_call_end|>',
}
GEMMA_TAGS = ("<|tool_call>", "<tool_call|>")
TASK = ToolSpec("create_task", "Add", TASK_SPEC["function"]["parameters"])


@pytest.mark.parametrize("own", [*WRITTEN])
@pytest.mark.parametrize("written", [*WRITTEN, "bare"])
def test_only_the_models_own_syntax_is_a_call(own: str, written: str) -> None:
    syntax = HERMES_TOOLS if own == "json" else mlx_syntax(own)
    text = WRITTEN.get(written, QWEN)
    said, calls, problem = read_tool_calls(f"볼게요. {text}", syntax, [TASK_SPEC])
    assert said == "볼게요."
    if own == written:
        assert problem is None and calls[0].arguments == {"title": "QZX"}
    else:
        assert calls == [] and problem is not None and problem[1] == "create_task"
        assert "QZX" not in problem[0]


@pytest.mark.parametrize("own", [*WRITTEN])
@pytest.mark.parametrize("written", [*WRITTEN])
def test_a_code_block_that_shows_a_call_is_text(own: str, written: str) -> None:
    syntax = HERMES_TOOLS if own == "json" else mlx_syntax(own)
    shown = f"예시예요.\n```xml\n{WRITTEN[written]}\n```\n태그는 `<tool_call>`이에요."
    assert read_tool_calls(shown, syntax, [TASK_SPEC]) == (shown, [], None)
    assert plain(shown, [], True) == shown
    # A real call after it is still one; one inside an unclosed fence is not hidden.
    after = read_tool_calls(f"{shown}\n{WRITTEN[own]}", syntax, [TASK_SPEC])
    assert after[0] == shown and len(after[1]) == 1
    assert spans(f"```\n{WRITTEN[written]}")


def test_code_inside_a_call_does_not_hide_the_next_one() -> None:
    call = WRITTEN["json"].replace("QZX", "```")
    assert len(read_tool_calls(f"{call}\n{call}", HERMES_TOOLS, [TASK_SPEC])[1]) == 2


def test_prose_that_names_a_tag_is_text() -> None:
    text = "Qwen은 <tool_call> 태그를 써요."
    assert spans(text) == [] and safe_length(text, GEMMA_TAGS) == len(text)


@pytest.mark.parametrize("written", ["json", "qwen3_coder", "pythonic", "bare"])
async def test_foreign_syntax_is_redone_and_never_streamed(written: str) -> None:
    syntax = mlx_syntax("gemma4")
    broken = WRITTEN.get(written, QWEN)
    model = Replies(list(f"볼게요. {broken}"), [WRITTEN["gemma4"]], syntax=syntax)
    llm = MlxChatLLM(MlxLocalRuntime(lambda _m: model), "m")
    text, final = await collect(llm.stream([Msg("user", "추가")], [TASK]))
    assert text.strip() == final.text == "볼게요."
    assert [c.name for c in final.tool_calls] == ["create_task"]
    redo = model.seen[1][-1]["content"]
    assert "not written in this model's tool call format" in redo and "QZX" not in redo
    assert redo.endswith('<|tool_call>call:create_task{title:<|"|>...<|"|>}<tool_call|>')
    always = Replies(list(broken), syntax=syntax)
    with pytest.raises(LLMError, match="tool_call_cut"):
        await collect(
            MlxChatLLM(MlxLocalRuntime(lambda _m: always), "m").stream([Msg("user", "x")], [TASK])
        )


def step(name: str, result: Any) -> AgentRunStep:
    return AgentRunStep(run_id="r", seq=1, kind="tool_result", tool_name=name, result_json=result)


def test_a_raw_call_becomes_what_happened() -> None:
    ran = [step("create_task", {"id": "t1"})]
    text = f"네. {WRITTEN['qwen3_coder']} 끝 {WRITTEN['gemma4']}"
    assert plain(text, ran, True) == (
        '네. (도구 create_task 결과: {"id": "t1"}) 끝 (도구 create_task 호출은 실행되지 않았어요)'
    )
    assert "t1" not in plain(text, ran, False)
    # The 0.4.2 case: cut off, no closing tags.
    cut = "<tool_call>\n<function=browser_type>\n<parameter=text>\n값"
    assert plain(cut, [], True) == "(도구 browser_type 호출은 실행되지 않았어요)"
    # A result that quotes markup does not bring it back.
    assert spans(plain(text, [step("create_task", {"page": QWEN})], True)) == []


async def test_old_answers_reach_models_and_the_screen_without_markup(
    app_client: Any,  # noqa: F811
) -> None:
    app, client = app_client
    set_router(client, adapter="rule")
    local = provider(client, "ollama", "qwen3")
    raw = f"네. {WRITTEN['json']}"
    llm = FakeLLM(answer("첫 답"), answer(raw), answer("끝"))
    app.state.llm_factory = Factory(llm)
    target = space(client, "old")["id"]
    first = post(client, target, "추가해", provider_id=local["id"]).json()["run"]["id"]
    wait_run(client, first)
    async with app.state.sessionmaker() as session:  # a row as 0.4.2 saved it
        row = await session.scalar(select(Message).where(Message.run_id == first))
        row.body = raw
        done = step("create_task", {"id": "t1"})
        done.run_id = first
        session.add(done)
        await session.commit()
    told = '네. (도구 create_task 결과: {"id": "t1"})'
    second = post(client, target, "또", provider_id=local["id"]).json()["run"]["id"]
    wait_run(client, second)
    assert [m.content for m in llm.calls[1] if m.role == "assistant"] == [told]
    shown = {m["run_id"]: m["body"] for m in client.get(f"{API}/spaces/{target}/messages").json()}
    assert shown[first] == told
    async with app.state.sessionmaker() as session:
        saved = {m.run_id: m.body for m in await session.scalars(select(Message)) if m.run_id}
    assert saved[first] == raw  # the old row is not rewritten
    assert saved[second] == "네. (도구 create_task 호출은 실행되지 않았어요)"  # a new one is plain
    # The same rows always give the same text, so the kept prompt still matches.
    third = post(client, target, "더", provider_id=local["id"]).json()["run"]["id"]
    wait_run(client, third)
    assert json.dumps(told) in json.dumps([m.content for m in llm.calls[2]])
    assert [m.content for m in llm.calls[2]][:1] == [m.content for m in llm.calls[1]][:1]
