"""An in-app model stuck in a loop is stopped: what counts as one (repetition.py), and what
is left of the answer, its tool call, its reasoning and the summary. Fake models."""

import json
import threading
from collections.abc import AsyncGenerator, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fakes import Factory
from fastapi.testclient import TestClient
from test_agents import API, post, provider, space, wait_run
from test_images import vision_folder

from argos.config import Settings
from argos.main import create_app
from argos.repetition import looped
from argos.runtime import (
    Again,
    Circled,
    MlxChatLLM,
    MlxLocalRuntime,
    Msg,
    Reasoning,
    RepeatedError,
    State,
    TextDelta,
    ToolSpec,
    _answer,  # pyright: ignore[reportPrivateUsage]
)


@pytest.fixture
def app_client(settings: Settings) -> Iterator[tuple[Any, TestClient]]:
    app = create_app(settings)
    with TestClient(app) as client:
        yield app, client


START = "바다 이야기를 써 볼게요.\n\n"
TWO = "아이는 창밖으로 손을 뻗었습니다. 비가 그치고 하늘이 푸르게 변했습니다.\n\n"
TOOL = ToolSpec(
    "create_task",
    "Create a task",
    {"type": "object", "properties": {"title": {"type": "string"}}, "required": ["title"]},
)


@pytest.mark.parametrize(
    "block",
    [
        "그 바다는 모든 것을 담고 있습니다.\n",
        TWO,  # two sentences in turn
        f"{TWO}아내는 배를 탔습니다.\n바람이 불었습니다.\n바다는 넓었습니다.\n",
        "**강아지**보다 ",
        "**12 월 11 일**부터 **12 월 14 일**까지 **4 일** 동안 ",
        "아",
    ],
)
def test_a_loop_is_found_wherever_it_is_cut_and_one_round_of_it_kept(block: str) -> None:
    text = START + block * 2000
    first = next(i for i in range(len(text)) if looped(text[:i]) is not None)
    assert 990 < first - len(START) <= max(1000, 5 * len(block)) + 1
    for end in range(first, first + len(block)):
        assert looped(text[:end]) == len(START + block)


CELL = '<rect width="10" height="10" fill="black"/>\n'


@pytest.mark.parametrize(
    "text",
    [
        START + TWO * 4,
        "수고했어요 " * 100,
        "| 시간 | 할 일 | 메모 |\n|---|---|---|\n" + "|  |  |  |\n" * 200,
        "".join(f"| {i}시 | 공부하기 | 도서관에서 |\n" for i in range(200)),
        "".join(
            f"{i}. **제목**: 왕실과 관직을 담당하는 직위를 뽑는 시험입니다.\n" for i in range(200)
        ),
        "- [ ] \n" * 300,
        "=" * 3000,
        "```json\n[" + "0, " * 2000,
        '[{"name": "", "price": null}, ' + '{"name": "", "price": null}, ' * 200,
        "<svg>" + CELL * 64,
        '<div class="board">\n' + '<div class="cell"></div>\n' * 144,
        "```python\n" + "    total = total + price\n" * 100,
    ],
)
def test_what_repeats_for_a_reason_is_no_loop(text: str) -> None:
    assert not [i for i in range(len(text) + 1) if looped(text[:i]) is not None]


class Stuck:
    """Writes `start`, then `block` until it is stopped (or a limit far off)."""

    answer_tokens = 0
    stop_repeats = False

    def __init__(self, start: str, block: str) -> None:
        self.start, self.block = start, block
        self.pieces = 0
        self.ended = threading.Event()
        self.prompts: list[Any] = []

    def generate(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]], thinking: bool = True
    ) -> Iterator[str]:
        self.prompts.append(messages)
        try:
            yield self.start
            for _ in range(3000):
                self.pieces += 1
                yield self.block
        finally:
            self.ended.set()


async def run(model: Stuck, stop: bool, tools: list[ToolSpec]) -> tuple[str, Any]:
    runtime = MlxLocalRuntime(lambda _m: model)
    llm = MlxChatLLM(runtime, "m")
    llm.stop_repeats = stop
    shown, end = "", None
    try:
        async for event in llm.stream([Msg("user", "써줘")], tools):
            if isinstance(event, TextDelta):
                shown += event.text
            else:
                end = event
    except RepeatedError as exc:
        end = exc
    # Really over: the next call gets the model at once.
    await runtime.run("m", lambda _m: None)
    assert model.ended.is_set() and not runtime.lock.locked()
    return shown, end


async def test_a_loop_ends_the_generation_and_only_when_asked() -> None:
    shown, end = await run(Stuck(START, TWO), True, [])
    assert isinstance(end, RepeatedError)
    assert end.text == START + TWO == shown[: len(shown) - end.extra]

    model = Stuck(START, TWO)
    shown, end = await run(model, False, [])
    assert not isinstance(end, RepeatedError) and model.pieces == 3000


async def test_a_loop_inside_a_tool_call_is_not_a_call() -> None:
    begun = "적어 둘게요. <tool_call>\n<function=create_task>\n<parameter=title>\n"
    shown, end = await run(Stuck(begun, "우유 사기 그리고 "), True, [TOOL])
    # Not asked again like a cut-off call: it would loop again.
    assert isinstance(end, RepeatedError) and end.extra == 0
    assert shown.strip() == "적어 둘게요."


def test_reasoning_in_a_loop_is_closed_and_without_a_budget_ends_the_answer() -> None:
    def tokens(enough: threading.Event | None) -> Iterator[Any]:
        for _ in range(5000):
            if enough is not None and enough.is_set():  # what close_reasoning does with it
                yield from (SimpleNamespace(text=t) for t in ("</think>", "답이에요"))
                return
            yield SimpleNamespace(text="다시 생각해 보면 ")

    def read(stop: bool, enough: threading.Event | None) -> str:
        hidden = Reasoning("<think>", "</think>", True)
        return "".join(_answer(tokens(enough), hidden, 100, None, stop, enough))

    assert read(True, threading.Event()) == "답이에요"
    assert read(False, threading.Event()) == ""
    with pytest.raises(RepeatedError):
        read(True, None)


def test_the_saved_answer_has_the_loop_once_and_the_setting_turns_it_off(
    app_client: Any, tmp_path: Path
) -> None:
    app, client = app_client
    folder = vision_folder(tmp_path)
    mlx = provider(client, "mlx_local", folder)
    model = Stuck(START, TWO)
    app.state.llm_factory = Factory(MlxChatLLM(MlxLocalRuntime(lambda _id: model), folder))
    target = space(client, "loop")["id"]

    def ask(body: str) -> tuple[dict[str, Any], str]:
        sent = post(client, target, body, provider_id=mlx["id"]).json()["run"]
        ended = wait_run(client, sent["id"])
        messages = client.get(f"{API}/spaces/{target}/messages").json()
        return ended, next(
            m["body"] for m in messages if m["run_id"] == sent["id"] and m["role"] == "assistant"
        )

    ended, body = ask("동화 써줘")
    assert ended["status"] == "error" and ended["error_text"].startswith("answer_repeated:")
    assert body.strip() == (START + TWO).strip()

    settings = {"answer_tokens": 8192, "stop_repeats": False}
    saved = client.patch(f"{API}/mlx/settings", json=settings).json()
    assert saved.items() >= settings.items()
    ended, body = ask("이어서 써줘")
    assert ended["status"] == "done" and body.count(TWO.strip()) == 3000
    # What the model read of the stopped answer: the loop once.
    assert json.dumps(model.prompts[-1], ensure_ascii=False).count("손을 뻗었습니다") == 1


class Circling(MlxChatLLM):
    """As with dotori's engine: "좋아요 🙂" and then a loop, until it is told what to do."""

    async def _run(
        self,
        messages: list[Msg],
        specs: list[dict[str, Any]],
        got: list[str],
        syntax: Any,
        again: Again,
        shown: int,
    ) -> AsyncGenerator[str | State | Circled]:
        said = "좋아요 🙂" + ("" if not again.made or again.watch else "빙글빙글")
        got.append(said + ("빙글빙글" if not again.made else " 끝" if again.watch else "빙글"))
        yield got[-1][shown:]
        if not again.made:
            yield Circled([1, 2, 3], 2, "좋아요 🙂")


@pytest.mark.parametrize(
    ("choice", "status", "body"),
    [
        ("anew", "done", "좋아요 🙂 끝"),
        ("on", "done", "좋아요 🙂빙글빙글빙글"),
        ("end", "error", "좋아요 🙂"),
        ("stop", "cancelled", "좋아요 🙂"),
        ("nothing", "error", "좋아요 🙂"),
        ("closed", "error", "좋아요 🙂"),
        ("nobody", "error", "좋아요 🙂"),
    ],
)
def test_the_user_is_asked_about_a_loop(
    app_client: Any, tmp_path: Path, choice: str, status: str, body: str
) -> None:
    app, client = app_client
    folder = vision_folder(tmp_path)
    mlx = provider(client, "mlx_local", folder)
    app.state.llm_factory = Factory(Circling(MlxLocalRuntime(), folder))
    runner, target = app.state.runner, space(client, "loop")["id"]
    runner.repeat_poll = 0.01
    if choice == "nothing":
        runner.repeat_wait = 0.1
    if choice == "closed":
        runner.alone_wait = 0.1

    def ask() -> str:
        return post(client, target, "써줘", provider_id=mlx["id"]).json()["run"]["id"]

    ended: dict[str, Any] = {}
    if choice == "nobody":  # no screen is open: not asked
        run = ask()
        ended = wait_run(client, run)
    else:
        with client.websocket_connect("/ws") as ws:
            run = ask()
            assert wait_run(client, run, "repeating")
            assert runner.gate.active == 0  # another turn may run meanwhile
            assert (
                client.post(f"{API}/runs/{run}/repeating", json={"choice": "?"}).status_code == 422
            )
            if choice in ("anew", "on", "end"):
                sent = client.post(f"{API}/runs/{run}/repeating", json={"choice": choice})
                assert sent.status_code == 204
            elif choice == "stop":
                client.post(f"{API}/runs/{run}/cancel")
            if choice != "closed":
                ended = wait_run(client, run)
            seen = ""
            while choice != "closed" and (event := ws.receive_json())["type"] not in (
                "agent.done",
                "agent.error",
            ):
                if event["type"] == "agent.token":
                    seen += event["text"]
                elif event["type"] == "agent.text":
                    seen = event["text"]
            if status == "done":
                assert seen == body
        if choice == "closed":
            ended = wait_run(client, run)
    late = client.post(f"{API}/runs/{run}/repeating", json={"choice": "on"})
    assert late.status_code == 409 and late.json()["code"] == "run_inactive"
    assert ended["status"] == status
    messages = client.get(f"{API}/spaces/{target}/messages").json()
    assert [m["body"] for m in messages if m["role"] == "assistant"] == [body]
    assert not runner.choices and not runner.attended
