"""How much of a conversation Qwen4 reads at each turn: only what is new. Through the whole
chat, with a stand-in for dotori's engine that counts (one letter is one token)."""

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_agents import post, provider, set_router, space, wait_run
from test_perception import LOCAL
from test_runtime import SsdEngine, fake_dotori

from argos import context_window
from argos.config import Settings
from argos.context_window import Room
from argos.main import create_app
from argos.prompt_memo import TAIL
from argos.runtime import Completion, MlxChatLLM, MlxLocalRuntime

NOTES = 1_000  # more than the time note and what else stands with a question
TEXT = "word " * 200


class Chat:
    def __init__(self, app: Any, client: TestClient, folder: Path) -> None:
        self.client = client
        self.runtime: MlxLocalRuntime = app.state.mlx
        self.aside = False

        async def connect(*_: Any) -> MlxChatLLM:  # a new one for each, as in the app
            llm = MlxChatLLM(self.runtime, str(folder))
            llm.keep_prompt = not self.aside
            return llm

        app.state.llm_factory = connect
        self.connection = provider(client, "ollama", "qwen3")
        set_router(client, adapter="rule")
        self.space = space(client, "work")["id"]
        self.engine: SsdEngine

    def say(self, body: str, *answers: str) -> int:
        """One turn; returns how many tokens were read for it."""
        self.engine.read.clear()
        self.engine.says = list(answers)
        run = post(self.client, self.space, body, provider_id=self.connection["id"]).json()["run"]
        done = wait_run(self.client, run["id"])
        assert done["status"] == "done", done
        return len(self.engine.read)

    def prompt(self) -> str:
        return "".join(map(chr, self.engine.heard[-1]))


@pytest.fixture
def chat(settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Chat]:
    folder = tmp_path / "qwen4"
    folder.mkdir()
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1:8000", client=LOCAL) as client:
        engines = fake_dotori(monkeypatch, folder, thinks=True)
        chat = Chat(app, client, folder)
        assert client.portal is not None
        client.portal.call(chat.runtime.run, str(folder), type)  # opens it
        (chat.engine,) = engines
        yield chat


def small(monkeypatch: pytest.MonkeyPatch, history: int) -> None:
    async def room(*_: Any) -> Room:
        return Room(prompt=60_000, history=history)

    monkeypatch.setattr(context_window, "room", room)


def test_a_later_turn_reads_the_last_question_and_answer_and_the_new_one(chat: Chat) -> None:
    chat.say(f"one {TEXT}", f"</t>first {TEXT}")
    for n in ("two", "three", "four"):
        read = chat.say(f"{n} {TEXT}", f"</t>answer to {n} {TEXT}")
        assert read <= 3 * len(TEXT) + NOTES
        assert f"one {TEXT}" in chat.prompt() and f"{n} {TEXT}" in chat.prompt()


def test_nor_does_a_turn_with_tool_steps_make_the_next_one_read_all(chat: Chat) -> None:
    chat.say(f"one {TEXT}", f"</t>first {TEXT}")
    chat.say(f"two {TEXT}", f"</t>second {TEXT}")
    call = json.dumps({"name": "list_tasks", "arguments": {}})
    steps = [f"</t><tool_call>{call}</tool_call>"] * 3
    chat.say(f"three {TEXT}", *steps, f"</t>third {TEXT}")
    assert chat.prompt().count('"tasks"') + chat.prompt().count("[]") >= 1  # they ran
    assert chat.say(f"four {TEXT}", f"</t>fourth {TEXT}") <= 3 * len(TEXT) + 2 * NOTES
    assert f"second {TEXT}".strip() in chat.prompt()


def jumps(chat: Chat, turns: int, thought: str = "") -> list[bool]:
    """At which turns more was read than what is new."""
    text = "word " * 120
    found: list[bool] = []
    for n in range(turns):
        read = chat.say(f"{n} {text}", f"{thought}</t>answer {n} {text}")
        found.append(read > 3 * len(text) + len(thought) + NOTES)
    return found


def test_a_full_conversation_is_summarised_once_in_a_while(
    chat: Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def summary(*_: Any) -> Completion:
        return Completion("- a fact")

    small(monkeypatch, 6_000)
    monkeypatch.setattr("argos.runner.complete", summary)
    found = jumps(chat, 40)
    assert "Summary by Argos" in chat.prompt()
    assert 2 <= sum(found) <= 6


def test_nor_is_it_read_anew_at_each_turn_when_no_summary_can_be_written(
    chat: Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(*_: Any) -> Any:
        raise RuntimeError("down")

    small(monkeypatch, 6_000)
    monkeypatch.setattr("argos.runner.complete", broken)
    found = jumps(chat, 40)
    assert "are not included here" in chat.prompt()
    assert 2 <= sum(found) <= 6


def test_thoughts_go_once_in_a_while_and_not_all_is_read_again_then(
    chat: Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    small(monkeypatch, 12_000)
    found = jumps(chat, 24, "hm " * 500)
    assert "Summary by Argos" not in chat.prompt()
    assert 2 <= sum(found) <= 5
    # Not all is read again then, but what stood behind the first of them.
    assert len(chat.engine.read) < len(chat.prompt()) / 2


def test_a_side_call_leaves_what_was_read(chat: Chat) -> None:
    chat.say(f"one {TEXT}", f"</t>first {TEXT}")
    memo = chat.runtime.memo
    text, marks = memo.text, len(memo.kept)
    chat.aside = True
    chat.say(f"aside {TEXT * 3}", "</t>x")
    assert memo.text is text and len(memo.kept) == marks
    chat.aside = False
    assert chat.say(f"two {TEXT}", "</t>y") <= 6 * len(TEXT) + 2 * NOTES + TAIL


def test_an_answer_that_broke_leaves_nothing_behind(
    chat: Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It is written behind what is kept, so that may be broken too."""
    chat.say(f"one {TEXT}", f"</t>first {TEXT}")

    def broken(*_: Any) -> Iterator[int]:
        raise ValueError("no memory left")
        yield 0

    with monkeypatch.context() as patch:
        patch.setattr(chat.engine, "stream", broken)
        with pytest.raises(AssertionError, match="error"):
            chat.say("two")
    assert chat.runtime.memo.kept == [] and chat.runtime.memo.text is None
    chat.say("three", "</t>third")
    assert chat.engine.read[:8] == [ord(c) for c in chat.prompt()[:8]]  # from its start


def test_dotoris_state_goes_back_and_is_lent_without_a_copy() -> None:
    """The real one, which `SsdState` stands in for."""
    model = pytest.importorskip("dotori.model")
    mx = pytest.importorskip("mlx.core")
    state: Any = model.State(0)
    keys = mx.zeros((1, 4))
    layers: dict[int, list[Any]] = {0: ["tail", "memory"], 1: [keys, keys, "x", keys, 1, None]}
    state.layers = layers
    state.n = 3
    mark = state.mark()
    assert mark.layers[1][0] is None  # a mark does not hold what grows
    state.n, state.layers[0], state.layers[1][4] = 9, ["later", "later"], 2
    with state.lend() as lent:
        assert lent.layers[1][0] is keys and state.layers[1][0] is None
        lent.n, lent.layers[0] = 12, ["answer", "answer"]
    assert (state.n, state.layers[0]) == (9, ["later", "later"])
    state.back(mark)
    assert (state.n, state.layers[0], state.layers[1][4]) == (3, ["tail", "memory"], 1)
    assert state.layers[1][0] is keys


def test_memories_do_not_say_in_which_language_the_user_writes(chat: Chat) -> None:
    said = chat.client.post("/api/v1/memories", json={"content": "漢字 이름, 한국어"})
    assert said.is_success
    chat.engine.rules.clear()
    chat.say("hello", "</t>hi")
    assert "漢字" in chat.prompt() and chat.engine.rules[-1][0] == "no stray Chinese"


def test_the_length_the_user_chose_counts_from_the_next_answer(chat: Chat) -> None:
    text = "가나다라 " * 1_200  # about 5,200 tokens, as the app counts them
    chat.say(f"one {text}", "</t>first")
    chat.say("two", "</t>second")
    assert f"one {text}".strip() in chat.prompt() and chat.runtime.memo.kept
    url, engine = "/api/v1/mlx/settings", chat.engine
    assert chat.client.patch(url, json={"qwen4_context": 12_000}).status_code == 200
    assert not chat.runtime.memo.kept and chat.runtime.model_id  # its memory is back
    chat.say("three", "</t>- a fact", "</t>third")
    assert text.strip() not in chat.prompt()
    assert "Summary by Argos" in chat.prompt() and not engine.closed
