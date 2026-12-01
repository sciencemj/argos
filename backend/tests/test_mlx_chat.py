"""Downloaded in-app MLX models as a chat connection ("이 Mac (MLX)"), and Tev1 decision
models as classification-only catalog entries. Fake MLX backend: no weights."""

import json
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from test_local_mlx import MESSAGES, FakeBackend, downloaded, everything

from argos import agents, classifier, local_mlx, providers, summarizer
from argos.classifier import ClassifyContext, MlxDecisionClassifier
from argos.config import Settings
from argos.harness import (
    HMsg,
    LLMDone,
    MlxChatLLM,
    ToolDef,
    _HoldToolCalls,  # pyright: ignore[reportPrivateUsage]
    mlx_messages,
    parse_tool_calls,
)
from argos.local_mlx import MlxError, MlxRuntime
from argos.main import create_app
from argos.models import Agent, AgentBackend
from argos.runner import chat_agent

QWEN, TEV = "qwen3.5-2b", "tev1-0.8b"


@pytest.fixture
def mac(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(local_mlx, "platform_ready", lambda: True)
    monkeypatch.setattr(local_mlx, "_installed", everything)


async def noop(args: dict[str, Any], ctx: Any) -> str:
    return ""


def tool(name: str, **properties: dict[str, Any]) -> ToolDef:
    return ToolDef(
        name=name,
        description=name,
        parameters={"type": "object", "properties": properties},
        kind="read",
        handler=noop,
    )


# --- runtime: streaming and label scores -----------------------------------------------------


async def test_stream_yields_pieces_and_refuses_decision_models(
    settings: Settings, mac: None
) -> None:
    downloaded(settings, QWEN)
    downloaded(settings, TEV)
    backend = FakeBackend(["안녕하세요, 무엇을 도와드릴까요?"])
    runtime = MlxRuntime(lambda: settings, backend)
    tools = [{"type": "function", "function": {"name": "x"}}]
    pieces = [p async for p in runtime.stream(QWEN, MESSAGES, max_tokens=50, tools=tools)]
    assert len(pieces) > 1 and "".join(pieces) == "안녕하세요, 무엇을 도와드릴까요?"
    assert backend.tools == [tools]
    assert backend.samples == [True]  # chat samples
    await runtime.generate(QWEN, MESSAGES, max_tokens=5)
    assert backend.samples == [True, False]  # the classifier stays greedy
    with pytest.raises(MlxError, match="only classifies"):
        async for _ in runtime.stream(TEV, MESSAGES, max_tokens=5):
            pass
    with pytest.raises(MlxError, match="not a decision model"):
        await runtime.choose(QWEN, MESSAGES, ["A", "B"])
    backend.scores = [{"A": 0.2, "B": 0.8}]
    assert await runtime.choose(TEV, MESSAGES, ["A", "B"]) == {"A": 0.2, "B": 0.8}
    assert runtime.loaded == TEV  # one model in memory: the chat model left first
    await runtime.stop()


async def test_leaving_a_stream_early_stops_the_generation(settings: Settings, mac: None) -> None:
    downloaded(settings, QWEN)
    backend = FakeBackend(["x" * 400])
    backend.piece, backend.piece_delay = 1, 0.01
    runtime = MlxRuntime(lambda: settings, backend)
    stream = runtime.stream(QWEN, MESSAGES, max_tokens=500)
    assert await anext(stream) == "x"
    await stream.aclose()  # the run was cancelled
    assert backend.stopped == [True] and backend.running == 0
    await runtime.generate(QWEN, MESSAGES, max_tokens=5)  # the lock was let go
    assert not backend.overlap
    await runtime.stop()


# --- the chat model: tool calls -------------------------------------------------------------


def test_parse_qwen_xml_tool_calls_with_schema_types() -> None:
    add = tool("add_task", title={"type": "string"}, priority={"type": "integer"})
    text = (
        "할 일로 넣을게요.\n<tool_call>\n<function=add_task>\n<parameter=title>\n3\n"
        "</parameter>\n<parameter=priority>\n2\n</parameter>\n</function>\n</tool_call>"
    )
    answer, calls = parse_tool_calls(text, [add])
    assert answer == "할 일로 넣을게요."
    assert [(c.name, json.loads(c.raw)) for c in calls] == [
        ("add_task", {"title": "3", "priority": 2})  # a string stays a string
    ]
    json_form = '<tool_call>{"name": "add_task", "arguments": {"title": "x"}}</tool_call>'
    assert [json.loads(c.raw) for c in parse_tool_calls(json_form, [add])[1]] == [{"title": "x"}]
    assert parse_tool_calls("그냥 답", [add]) == ("그냥 답", [])


def test_tool_call_text_never_streams() -> None:
    held = _HoldToolCalls()
    shown = [held.feed(p) for p in ["답이에요 <to", "ol_call>\n<function=x>", "...</tool_call>"]]
    assert "".join(shown) + held.flush() == "답이에요 "
    held = _HoldToolCalls()
    shown = [held.feed(p) for p in ["1 < 2", " and <t"]]
    assert "".join(shown) + held.flush() == "1 < 2 and <t"  # not a call after all


def test_mlx_messages_are_text_with_object_arguments() -> None:
    from argos.harness import PendingCall

    history = [
        HMsg("user", "할 일 추가해 줘"),
        HMsg("assistant", "", calls=(PendingCall("c1", "add_task", raw='{"title": "x"}'),)),
        HMsg("tool", "ok", call_id="c1", name="add_task"),
    ]
    messages = mlx_messages("system", history)
    assert messages[2]["tool_calls"][0]["function"] == {
        "name": "add_task",
        "arguments": {"title": "x"},
    }
    assert messages[3] == {"role": "tool", "content": "ok", "name": "add_task"}


async def test_chat_llm_streams_the_answer_and_returns_calls(settings: Settings, mac: None) -> None:
    downloaded(settings, QWEN)
    reply = "확인할게요.<tool_call>\n<function=get_today>\n</function>\n</tool_call>"
    runtime = MlxRuntime(lambda: settings, FakeBackend([reply]))
    llm = MlxChatLLM(runtime, QWEN)
    events = [
        e async for e in llm.turn("system", [HMsg("user", "오늘 뭐 있어?")], [tool("get_today")])
    ]
    done = events[-1]
    assert isinstance(done, LLMDone) and done.text == "확인할게요."
    assert [c.name for c in done.calls] == ["get_today"]
    assert "".join(e.text for e in events[:-1] if not isinstance(e, LLMDone)) == "확인할게요."
    await runtime.stop()


# --- routing: chat settings, the built-in local agent, private chat ---------------------------


def default_chat(model: str) -> Agent:
    runner = Agent(name="argos", display_name="Argos", backend=AgentBackend.NATIVE, is_builtin=True)
    return chat_agent(runner, {"provider_id": "mlx", "model": model, "effort": None})[0]


def test_chat_on_mlx_needs_a_downloaded_chat_model(settings: Settings, mac: None) -> None:
    with pytest.raises(agents.AgentUnavailable, match="먼저 내려받아"):
        agents.local_target(default_chat(QWEN), settings)
    downloaded(settings, QWEN)
    downloaded(settings, TEV)
    provider, model = agents.local_target(default_chat(QWEN), settings)
    assert (provider.id, provider.kind, provider.locality, model) == ("mlx", "mlx", "device", QWEN)
    with pytest.raises(agents.AgentUnavailable, match="분류 전용"):
        agents.local_target(default_chat(TEV), settings)
    with pytest.raises(agents.AgentUnavailable, match="없는 모델"):
        agents.local_target(default_chat("gpt-9"), settings)


def test_local_agent_follows_an_mlx_classifier_and_may_go_private(
    settings: Settings, mac: None
) -> None:
    downloaded(settings, QWEN)
    downloaded(settings, TEV)
    local = Agent(name="local", display_name="로컬", backend=AgentBackend.OLLAMA, is_builtin=True)
    on_qwen = settings.model_copy(update={"classifier_provider": "mlx", "classifier_model": QWEN})
    assert agents.local_target(local, on_qwen) == (providers.MLX_PROVIDER, QWEN)
    assert agents.private_allowed(local, on_qwen)
    on_tev = settings.model_copy(update={"classifier_provider": "mlx", "classifier_model": TEV})
    with pytest.raises(agents.AgentUnavailable):  # a decision model cannot chat
        agents.local_target(local, on_tev)


def test_build_adapter_runs_mlx_chat_through_the_harness(settings: Settings, mac: None) -> None:
    from argos.harness import NativeHarnessAdapter

    downloaded(settings, QWEN)
    runtime = MlxRuntime(lambda: settings, FakeBackend())
    local_mlx.set_runtime(runtime)
    try:
        adapter = agents.build_adapter(default_chat(QWEN), settings)
        assert isinstance(adapter, NativeHarnessAdapter)
        assert isinstance(adapter._llm, MlxChatLLM)  # pyright: ignore[reportPrivateUsage]
    finally:
        local_mlx.set_runtime(None)
    with pytest.raises(agents.AgentUnavailable, match="MLX"):
        agents.build_adapter(default_chat(QWEN), settings)  # no runtime: not in this app


# --- Tev1: classification only ---------------------------------------------------------------


def context(**kw: Any) -> ClassifyContext:
    tz = ZoneInfo("Asia/Seoul")
    base: dict[str, Any] = {
        "now": datetime(2026, 12, 1, 3, tzinfo=UTC),
        "tz": tz,
        "channel_name": "inbox",
        "channel_kind": "system",
        "channel_names": ["알고리즘", "일상"],
        "channel_kinds": {"알고리즘": "course"},
        "personal_channel": "일상",
        "language": "ko",
    }
    return ClassifyContext(**(base | kw))


async def test_tev1_classifies_with_label_scores(settings: Settings, mac: None) -> None:
    downloaded(settings, TEV)
    backend = FakeBackend()
    # type: task (A) is likeliest; channel: 알고리즘 (A)
    backend.scores = [{"A": 0.7, "B": 0.1, "C": 0.1, "D": 0.1}, {"A": 0.9, "B": 0.05, "C": 0.05}]
    runtime = MlxRuntime(lambda: settings, backend)
    suggestion = await MlxDecisionClassifier(runtime, TEV).classify("과제 3 내일까지", context())
    assert (suggestion.type, suggestion.channel_hint) == ("task", "알고리즘")
    assert suggestion.confidence == pytest.approx(0.7 * 0.9)
    assert suggestion.due_at is not None  # 내일, from the grammar
    system, user = backend.choices[0][1]
    assert system["content"].startswith("Evaluate the supplied decision task")
    task = json.loads(user["content"])
    assert task["state"] == "과제 3 내일까지"
    assert [o["label"] for o in task["options"]] == ["A", "B", "C", "D"]
    assert [o["key"] for o in task["options"]] == ["task", "event", "idea", "study_note"]
    await runtime.stop()


def test_tev1_is_a_classifier_but_never_writes(settings: Settings, mac: None) -> None:
    downloaded(settings, TEV)
    runtime = MlxRuntime(lambda: settings, FakeBackend())
    config = settings.model_copy(update={"classifier_provider": "mlx", "classifier_model": TEV})
    assert isinstance(classifier.build_classifier(config, runtime), MlxDecisionClassifier)
    assert summarizer.build_text_model(config, runtime) is None  # no LMS summaries
    assert summarizer.build_summarizer(config, runtime) is None
    assert local_mlx.chat_models(config) == []  # not offered for chat


# --- API ------------------------------------------------------------------------------------


def state_of(client: TestClient) -> Any:
    return client.app.state  # type: ignore[attr-defined]


@pytest.fixture
def app(settings: Settings, mac: None) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as client:
        state = state_of(client)
        state.mlx.backend = FakeBackend(["비밀 답이에요"])
        yield client


def test_chat_model_list_and_default_chat_on_mlx(app: TestClient) -> None:
    state = state_of(app)
    assert all(not m["in_app"] for m in app.get("/api/v1/chat/models").json()["models"])
    downloaded(state.settings, QWEN)
    downloaded(state.settings, TEV)
    models = app.get("/api/v1/chat/models").json()["models"]  # fresh, despite the cache
    in_app = [m for m in models if m["in_app"]]
    assert in_app == [
        {
            "provider_id": "mlx",
            "provider_name": "이 Mac (MLX)",
            "model": QWEN,
            "remote": False,
            "label": "Qwen3.5-2B",
            "in_app": True,
        }
    ]  # Tev1 is classification only
    saved = app.put("/api/v1/settings/chat", json={"provider_id": "mlx", "model": QWEN})
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert (body["provider_name"], body["resolved_model"], body["problem"]) == (
        "이 Mac (MLX)",
        QWEN,
        None,
    )
    # MLX ignores the reasoning effort: the picker hides it.
    assert (body["provider_kind"], body["effort_supported"]) == ("mlx", False)
    catalog = {m["key"]: m["chat"] for m in app.get("/api/v1/settings/mlx").json()["models"]}
    assert catalog == {"lfm3-1.7b": True, "qwen3.5-2b": True, "tev1-0.8b": False, "tev1-4b": False}


def test_private_chat_on_the_mlx_classifier_model(app: TestClient) -> None:
    state = state_of(app)
    downloaded(state.settings, QWEN)
    picked = app.put("/api/v1/settings/classifier", json={"provider": "mlx", "model": QWEN})
    assert picked.status_code == 200, picked.text
    agents_list = {a["name"]: a for a in app.get("/api/v1/agents").json()}
    assert agents_list["local"]["private_ok"] is True
    response = app.post(
        "/api/v1/agents/local/private", json={"turns": [{"role": "user", "text": "안녕"}]}
    )
    lines = [json.loads(line) for line in response.text.splitlines() if line.strip()]
    assert "".join(line.get("token", "") for line in lines) == "비밀 답이에요"
    assert lines[-1] == {"done": True}


def test_runtime_is_registered_for_the_app_only_while_it_runs(settings: Settings) -> None:
    with TestClient(create_app(settings)) as client:
        state = state_of(client)
        assert local_mlx.runtime() is state.mlx
    assert local_mlx.runtime() is None


# --- review fixes: Tev1 never chats, complete tool calls, the abstention option ----------------


async def test_generate_refuses_decision_models(settings: Settings, mac: None) -> None:
    downloaded(settings, TEV)
    backend = FakeBackend()
    runtime = MlxRuntime(lambda: settings, backend)
    with pytest.raises(MlxError, match="only classifies"):
        await runtime.generate(TEV, MESSAGES, max_tokens=5)
    assert backend.loads == [] and backend.prompts == []  # never loaded for writing
    await runtime.stop()


def test_chat_settings_refuse_classification_only_models(app: TestClient) -> None:
    for model in ("tev1-0.8b", "tev1-4b"):
        refused = app.put("/api/v1/settings/chat", json={"provider_id": "mlx", "model": model})
        assert refused.status_code == 422, refused.text
        assert "분류 전용" in refused.text
    unknown = app.put("/api/v1/settings/chat", json={"provider_id": "mlx", "model": "gpt-9"})
    assert unknown.status_code == 422
    ok = app.put("/api/v1/settings/chat", json={"provider_id": "mlx", "model": QWEN})
    assert ok.status_code == 200, ok.text
    # Changing only the model keeps the stored "mlx" connection, and the same check.
    refused = app.put("/api/v1/settings/chat", json={"model": TEV})
    assert refused.status_code == 422
    assert app.get("/api/v1/settings/chat").json()["model"] == QWEN


def test_incomplete_or_invalid_tool_calls_never_run() -> None:
    add = tool("add_task", title={"type": "string"}, priority={"type": "integer"})
    complete = (
        "<tool_call>\n<function=add_task>\n<parameter=title>\nx\n</parameter>\n"
        "</function>\n</tool_call>"
    )
    assert len(parse_tool_calls(complete, [add])[1]) == 1
    cut_offs = [
        complete.removesuffix("</tool_call>"),  # max tokens before the closing tag
        complete.removesuffix("\n</function>\n</tool_call>"),
        "<tool_call>\n<function=add_task>\n<parameter=title>\nx",
        "<tool_call>\n<function=add_task>\n</tool_call>",  # function never closed
        '<tool_call>{"name": "add_task", "arguments": {"title": "x"}',
        '<tool_call>{"name": "add_task", "arguments": {"title": "x"</tool_call>',
    ]
    for text in cut_offs:
        answer, calls = parse_tool_calls("먼저 확인할게요." + text, [add])
        assert (answer, calls) == ("먼저 확인할게요.", []), text
    invalid = [
        # an integer parameter that is not JSON
        "<tool_call>\n<function=add_task>\n<parameter=priority>\nhigh\n</parameter>\n"
        "</function>\n</tool_call>",
        '<tool_call>{"name": "add_task", "arguments": "{not json"}</tool_call>',
        '<tool_call>{"name": "add_task", "arguments": [1, 2]}</tool_call>',
    ]
    for text in invalid:
        assert parse_tool_calls(text, [add])[1] == [], text
    as_string = '<tool_call>{"name": "add_task", "arguments": "{\\"title\\": \\"x\\"}"}</tool_call>'
    assert [json.loads(c.raw) for c in parse_tool_calls(as_string, [add])[1]] == [{"title": "x"}]


def test_decision_task_always_keeps_the_abstention_option() -> None:
    names = [f"과목{i}" for i in range(30)]
    criteria = {n: f"About the course '{n}'" for n in names} | {classifier.NO_CHANNEL: "none"}
    _, keys = classifier.decision_task("x", {"instructions": "?", "criteria": criteria})
    assert len(keys) == len(classifier.LABELS) == 24
    assert keys["X"] == classifier.NO_CHANNEL  # the last slot, never cut
    assert list(keys.values())[:23] == names[:23]
    few = {"a": "a", classifier.NO_CHANNEL: "none"}
    _, keys = classifier.decision_task("x", {"instructions": "?", "criteria": few})
    assert keys == {"A": "a", "B": classifier.NO_CHANNEL}


async def test_tev1_can_abstain_with_many_channels(settings: Settings, mac: None) -> None:
    downloaded(settings, TEV)
    backend = FakeBackend()
    names = [f"과목{i}" for i in range(25)]  # 25 channels + "none of these" = 26 options
    backend.scores = [{"C": 0.9}, {"X": 0.8}]  # idea; none of these
    runtime = MlxRuntime(lambda: settings, backend)
    ctx = context(channel_names=names, channel_kinds=dict.fromkeys(names, "course"))
    suggestion = await MlxDecisionClassifier(runtime, TEV).classify("새 아이디어", ctx)
    assert (suggestion.type, suggestion.channel_hint) == ("idea", None)
    task = json.loads(backend.choices[1][1][1]["content"])
    assert task["options"][-1] == {
        "label": "X",
        "key": classifier.NO_CHANNEL,
        "description": "General school matters, or none of these",
    }
    await runtime.stop()


def test_a_model_only_change_is_checked_against_the_inherited_mlx_connection(
    app: TestClient,
) -> None:
    state = state_of(app)
    downloaded(state.settings, QWEN)
    picked = app.put("/api/v1/settings/classifier", json={"provider": "mlx", "model": QWEN})
    assert picked.status_code == 200, picked.text
    assert app.get("/api/v1/settings/chat").json()["provider_id"] is None  # follows the classifier
    refused = app.put("/api/v1/settings/chat", json={"model": TEV})
    assert refused.status_code == 422, refused.text
    assert "분류 전용" in refused.text
    assert app.put("/api/v1/settings/chat", json={"model": "gpt-9"}).status_code == 422
    assert app.get("/api/v1/settings/chat").json()["model"] is None  # nothing was saved
    ok = app.put("/api/v1/settings/chat", json={"model": QWEN})
    assert ok.status_code == 200, ok.text
    # An effort-only change never trips over the stored model.
    assert app.put("/api/v1/settings/chat", json={"effort": None}).status_code == 200


def test_a_call_with_a_malformed_parameter_never_runs() -> None:
    add = tool("add_task", title={"type": "string"}, notes={"type": "string"})

    def call(body: str) -> str:
        return f"<tool_call>\n<function=add_task>\n{body}\n</function>\n</tool_call>"

    good = "<parameter=title>\nx\n</parameter>\n<parameter=notes>\ny\n</parameter>"
    assert [json.loads(c.raw) for c in parse_tool_calls(call(good), [add])[1]] == [
        {"title": "x", "notes": "y"}
    ]
    malformed = [
        "<parameter=title>\nx\n</parameter>\n<parameter=notes>\ny",  # left open
        "<parameter=title>\nx\n<parameter=notes>\ny\n</parameter>",  # opened inside a value
        "<parameter=title>\nx\n</parameter>\n<parameter=title>\nz\n</parameter>",  # twice
        "<parameter=title>\nx\n</parameter>\nand also notes",  # stray text
        "<parameter title>\nx\n</parameter>",  # not a parameter tag
    ]
    for body in malformed:
        assert parse_tool_calls(call(body), [add])[1] == [], body


@pytest.mark.parametrize("classifier_model", [TEV, None], ids=["tev1-active", "mlx-off"])
def test_a_classifier_that_cannot_chat_leaves_chat_on_the_default_connection(
    app: TestClient, classifier_model: str | None
) -> None:
    state = state_of(app)
    downloaded(state.settings, TEV)
    picked = app.put(
        "/api/v1/settings/classifier", json={"provider": "mlx", "model": classifier_model}
    )
    assert picked.status_code == 200, picked.text
    config: Settings = state.settings
    # Routing and saving use the same rule: chat runs on the default (Ollama) connection.
    assert agents.classifier_connection(config) is None
    inherited = agents.inherited_connection(config)
    assert inherited.kind == "ollama" and inherited.id != providers.MLX_PROVIDER_ID
    saved = app.put("/api/v1/settings/chat", json={"model": "llama3.2"})
    assert saved.status_code == 200, saved.text
    assert saved.json()["model"] == "llama3.2"
    runner = Agent(name="argos", display_name="Argos", backend=AgentBackend.NATIVE, is_builtin=True)
    agent = chat_agent(runner, {"provider_id": None, "model": "llama3.2", "effort": None})[0]
    assert agents.local_target(agent, config) == (inherited, "llama3.2")


def test_only_openai_compatible_adapters_use_the_reasoning_effort() -> None:
    kinds = ("ollama", "openai", "mlx", "anthropic", "google")
    assert [agents.uses_effort(k) for k in kinds] == [True, True, False, False, False]
