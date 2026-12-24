"""Raw tool-call markup: another model's syntax is asked for again and never run, prose
and code that show one stay text, and saved answers are told as what happened."""

import json
from typing import Any

import pytest
from fakes import Factory, FakeLLM, answer
from sqlalchemy import select
from test_agents import API, post, provider, set_router, space, wait_run
from test_images import app_client  # noqa: F401  # pyright: ignore[reportUnusedImport]
from test_runtime import CREATE_TASK, OWN_CALLS, TASK_SPEC, Replies, collect, mlx_syntax

from argos.call_markup import find, plain
from argos.models import AgentRunStep, Message
from argos.runtime import MlxChatLLM, MlxLocalRuntime, Msg, read_tool_calls

BARE = OWN_CALLS["qwen3_coder"].removeprefix("<tool_call>\n").removesuffix("\n</tool_call>")
WRITTEN = {**OWN_CALLS, "bare": BARE}
NAMES = ["create_task"]


def llm(model: Replies) -> MlxChatLLM:
    return MlxChatLLM(MlxLocalRuntime(lambda _m: model), "m")


@pytest.mark.parametrize("own", [*OWN_CALLS])
@pytest.mark.parametrize("written", [*WRITTEN])
def test_only_the_models_own_syntax_is_a_call(own: str, written: str) -> None:
    text = f"볼게요. {WRITTEN[written]}"
    said, calls, problem = read_tool_calls(text, mlx_syntax(own), [TASK_SPEC])
    assert said == "볼게요."
    if own == written:
        assert problem is None and calls[0].arguments == {"title": "A"}
    else:
        assert calls == [] and problem is not None and problem[1] == "create_task"
    # Next to a call of its own, neither runs.
    if own != written:
        both = f"{OWN_CALLS[own]}\n{WRITTEN[written]}"
        assert read_tool_calls(both, mlx_syntax(own), [TASK_SPEC])[1] == []


@pytest.mark.parametrize("own", [*OWN_CALLS])
@pytest.mark.parametrize("written", [*WRITTEN])
async def test_foreign_syntax_is_written_again_and_never_shown(own: str, written: str) -> None:
    if own == written:
        return
    syntax = mlx_syntax(own)
    for cut in (0, 3, 25):  # whole, or the reply ended inside it
        raw = WRITTEN[written]
        broken = f"볼게요.\n{raw[: len(raw) - cut]}"
        model = Replies(list(broken), [OWN_CALLS[own]], syntax=syntax)
        text, final = await collect(llm(model).stream([Msg("user", "추가")], [CREATE_TASK]))
        assert text.strip() == final.text == "볼게요.", broken
        assert [c.arguments for c in final.tool_calls] == [{"title": "A"}]
        redo = model.seen[1][-1]["content"]
        assert "Nothing ran" in redo and syntax[0] in redo and '"A"' not in redo


@pytest.mark.parametrize("own", [*OWN_CALLS])
@pytest.mark.parametrize(
    "prose",
    [
        "Qwen은 <tool_call> 태그를, Gemma는 <|tool_call> 태그를 써요.",
        "LFM은 <|tool_call_start|>[이름(값)]<|tool_call_end|> 형식이에요.",
        '<|tool_call_start|>[get_weather(city="서울")]<|tool_call_end|>',
        "<function=create_task> 태그로 열고 </function>으로 닫아요.",
        "여는 태그는 <function=",
        "a < b이고 <|처럼 써요.",
        "이렇게요:\n```\n{}\n```",
        "예시:\n\n````md\n```\n{}\n```\n````\n끝.",
        "예시:\n\n    {}\n\n끝.",
        "이렇게 `{}` 써요.",
    ],
)
async def test_prose_and_code_about_other_formats_stay_text(own: str, prose: str) -> None:
    if own == "pythonic" and "[" in prose:
        return  # its own format
    for written, call in WRITTEN.items():
        if written == own:
            continue
        shown = prose.replace("{}", call.replace("\n", "\n    ") if "    {}" in prose else call)
        if "`{}`" in prose and "\n" in call:
            continue
        model = Replies(list(shown), syntax=mlx_syntax(own))
        text, final = await collect(llm(model).stream([Msg("user", "형식은?")], [CREATE_TASK]))
        assert text == final.text == shown and len(model.seen) == 1
        assert plain(shown, [], NAMES) == shown


@pytest.mark.parametrize("own", [*OWN_CALLS])
async def test_a_whole_call_inside_a_sentence_is_not_run_but_asked_about(own: str) -> None:
    call, syntax = OWN_CALLS[own], mlx_syntax(own)
    fenced = f"이렇게 써요.\n\n```\n{call}\n```"
    model = Replies(list(f"예를 들어 {call} 처럼 쓰면 돼요."), [fenced], syntax=syntax)
    text, final = await collect(llm(model).stream([Msg("user", "예시")], [CREATE_TASK]))
    assert final.tool_calls == [] and final.text == f"예를 들어\n\n{fenced}" and call in text
    assert "in the middle of a sentence" in model.seen[1][-1]["content"]


@pytest.mark.parametrize("own", [*OWN_CALLS])
@pytest.mark.parametrize(
    "shape",
    [
        "{}",
        "볼게요. {}",
        "{}확인할게요.",
        "네.\n{}\n기다려 주세요.",
        "볼게요. {}{}",
        "{}{}확인할게요.",
    ],
)
def test_real_calls_with_words_around_them_still_run(own: str, shape: str) -> None:
    text = shape.replace("{}", OWN_CALLS[own])
    _, calls, problem = read_tool_calls(text, mlx_syntax(own), [TASK_SPEC])
    assert problem is None and len(calls) == shape.count("{}")


def test_markup_in_a_calls_own_value_is_its_value() -> None:
    call = OWN_CALLS["gemma4"].replace(">A<", f">{BARE}<")
    _, calls, problem = read_tool_calls(call, mlx_syntax("gemma4"), [TASK_SPEC])
    assert problem is None and calls[0].arguments == {"title": BARE}


# Saved answers ---------------------------------------------------------------------------


def ran(args: dict[str, Any], result: Any) -> list[AgentRunStep]:
    base = {"run_id": "r", "tool_name": "create_task"}
    return [
        AgentRunStep(**base, seq=1, kind="tool_call", args_json=args),
        AgentRunStep(**base, seq=2, kind="tool_result", result_json=result),
    ]


NOT_RUN = "(글로만 쓴 도구 create_task 호출은 실행되지 않았어요)"


@pytest.mark.parametrize("written", [*WRITTEN])
def test_a_raw_call_becomes_what_happened(written: str) -> None:
    text = f"네.\n{WRITTEN[written]}\n끝"
    done = ran({"title": "A"}, {"id": "t1"})
    assert plain(text, done, NAMES) == '네.\n(도구 create_task 결과: {"id": "t1"})\n끝'
    assert plain(text, done, NAMES, results=False) == "네.\n\n끝"
    assert plain(WRITTEN[written], done, NAMES, results=False) == "(도구를 썼어요)"
    assert plain(text, [], NAMES) == f"네.\n{NOT_RUN}\n끝"
    # Another call of the same tool ran: not this one.
    assert plain(text, ran({"title": "다른 일"}, {"id": "t1"}), NAMES) == f"네.\n{NOT_RUN}\n끝"
    # A result that quotes markup does not bring it back.
    assert find(plain(text, ran({"title": "A"}, {"page": BARE}), NAMES), NAMES) == []


def test_a_cut_off_call_in_an_old_answer_was_not_run() -> None:
    assert plain("<tool_call>\n<function=create_task>\n<parameter=title>\n값", [], NAMES) == NOT_RUN


async def test_old_answers_reach_models_and_the_screen_without_markup(
    app_client: Any,  # noqa: F811
) -> None:
    app, client = app_client
    set_router(client, adapter="rule")
    local = provider(client, "ollama", "qwen3")
    model = FakeLLM(answer("첫 답"), answer("끝"))
    app.state.llm_factory = Factory(model)
    target = space(client, "old")["id"]
    first = post(client, target, "추가해", provider_id=local["id"]).json()["run"]["id"]
    wait_run(client, first)
    raw = f"네.\n{WRITTEN['json_tools']}"
    async with app.state.sessionmaker() as session:  # a row as 0.4.2 saved it
        row = await session.scalar(select(Message).where(Message.run_id == first))
        row.body = raw
        for step in ran({"title": "A"}, {"id": "t1"}):
            step.run_id, step.seq = first, step.seq + 100
            session.add(step)
        await session.commit()
    told = '네.\n(도구 create_task 결과: {"id": "t1"})'
    wait_run(client, post(client, target, "또", provider_id=local["id"]).json()["run"]["id"])
    # The model hears of the call once, from the record before the next question.
    assert [m.content for m in model.calls[1] if m.role == "assistant"] == ["네."]
    asked = model.calls[1][-1].content
    assert asked.count("create task") == 1 and "about “A”: done" in asked and "t1" not in asked
    shown = {m["run_id"]: m["body"] for m in client.get(f"{API}/spaces/{target}/messages").json()}
    assert shown[first] == told
    async with app.state.sessionmaker() as session:
        row = await session.scalar(select(Message).where(Message.run_id == first))
        assert row.body == raw  # the row is not rewritten
    # Nor does a cloud model get what came back.
    cloud = provider(client, "anthropic", "claude", api_key="k", allow_in_auto=True)
    app.state.llm_factory = Factory(remote := FakeLLM(answer("네")))
    wait_run(client, post(client, target, "더", provider_id=cloud["id"]).json()["run"]["id"])
    sent = json.dumps([m.content for m in remote.calls[0]], ensure_ascii=False)
    assert "create task" in sent and "tool_call" not in sent and "t1" not in sent
