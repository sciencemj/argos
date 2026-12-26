"""What Qwen4 thought before its earlier answers: stored apart from the messages, given back to
its own engine only, left out before anything else, and gone with the message. Fake models."""

import json
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fakes import Factory, FakeLLM, answer
from fastapi.testclient import TestClient
from test_agents import API, post, provider, set_router, space, wait_run
from test_perception import LOCAL

from argos import context_window, perception, services
from argos.config import Settings
from argos.context_window import Room, bound, size, tokens
from argos.main import create_app
from argos.models import Message
from argos.runtime import MlxChatLLM, MlxLocalRuntime, Msg, Reasoning


class Thinker:
    """An in-app model that leaves its thoughts as dotori's engine does."""

    def __init__(self, long: int = 1) -> None:
        self.thoughts, self.long = "", long
        self.prompts: list[list[dict[str, Any]]] = []

    def generate(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]], thinking: bool = True
    ) -> Iterator[str]:
        self.prompts.append(messages)
        n = len(self.prompts)
        yield f"답 {n}"
        self.thoughts = f"속생각 {n} " + "가" * self.long


class Chat:
    def __init__(self, app: Any, client: TestClient, folder: Path) -> None:
        self.app, self.client = app, client
        self.model = Thinker()
        runtime = MlxLocalRuntime(lambda _m: self.model)
        self.llm = MlxChatLLM(runtime, str(folder))
        app.state.llm_factory = Factory(self.llm)
        self.connection = provider(client, "ollama", "qwen3")
        set_router(client, adapter="rule")
        self.space = space(client, "work")["id"]

    def say(self, body: str) -> dict[str, Any]:
        run = post(self.client, self.space, body, provider_id=self.connection["id"]).json()["run"]
        done = wait_run(self.client, run["id"])
        assert done["status"] == "done", done
        return done

    def told(self) -> list[str | None]:
        """The thoughts with each earlier answer of the last prompt."""
        return [
            m.get("reasoning_content") for m in self.model.prompts[-1] if m["role"] == "assistant"
        ]

    def stored(self) -> list[tuple[str, str]]:
        with sqlite3.connect(self.app.state.settings.db_file) as db:
            return db.execute(
                "SELECT body, sources FROM message_thoughts ORDER BY rowid"
            ).fetchall()

    def messages(self) -> list[dict[str, Any]]:
        return self.client.get(f"{API}/spaces/{self.space}/messages").json()

    def delete(self, message_id: str) -> None:
        async def remove() -> None:
            async with self.app.state.sessionmaker() as session:
                await services.delete(session, self.app.state.hub, Message, message_id, "user")

        assert self.client.portal is not None
        self.client.portal.call(remove)


@pytest.fixture
def chat(settings: Settings, tmp_path: Path) -> Iterator[Chat]:
    folder = tmp_path / "qwen4"
    folder.mkdir()
    (folder / "experts.bin").touch()
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1:8000", client=LOCAL) as client:
        yield Chat(app, client, folder)


def test_thoughts_come_back_with_their_answers_and_show_nowhere(chat: Chat) -> None:
    chat.say("하나")
    chat.say("둘")
    chat.say("셋")
    assert chat.told() == ["속생각 1 가", "속생각 2 가"]
    assert len(chat.stored()) == 3
    assert all(json.loads(sources) == [chat.space] for _, sources in chat.stored())
    # Only in their table: not in the ledger, the run, its steps, or what the API gives.
    with sqlite3.connect(chat.app.state.settings.db_file) as db:
        tables = [n for (n,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        found = {
            t for t in tables for row in db.execute(f'SELECT * FROM "{t}"') if "속생각" in str(row)
        }
    assert found == {"message_thoughts"}
    assert "속생각" not in json.dumps(chat.messages(), ensure_ascii=False)


def test_a_deleted_message_takes_its_thoughts_along_and_undo_does_not_bring_them(
    chat: Chat,
) -> None:
    chat.say("하나")
    reply = chat.messages()[-1]["id"]
    chat.delete(reply)
    assert chat.stored() == []
    log = chat.client.get(f"{API}/events-log").json()
    entry = next(e for e in log if e["object_id"] == reply and e["kind"] == "object.deleted")
    assert chat.client.post(f"{API}/events-log/{entry['id']}/undo").status_code == 200
    assert chat.stored() == []


def test_switched_off_none_are_stored_or_sent(chat: Chat) -> None:
    chat.say("하나")
    url = f"{API}/mlx/settings"
    config = chat.client.get(url).json()
    assert config["qwen4_thoughts"] is True
    assert chat.client.put(url, json={**config, "qwen4_thoughts": False}).status_code == 200
    assert chat.stored() == []
    chat.say("둘")
    assert chat.told() == [None] and chat.stored() == []


def test_only_dotoris_engine_keeps_them(chat: Chat) -> None:
    (Path(chat.llm.model) / "experts.bin").unlink()
    chat.say("하나")
    chat.say("둘")
    assert chat.told() == [None] and chat.stored() == []


def test_another_model_and_the_cloud_never_get_them(chat: Chat) -> None:
    chat.say("하나")
    other = FakeLLM(answer("네"))
    chat.app.state.llm_factory = Factory(other)
    cloud = provider(chat.client, "anthropic", "claude-opus-5-5", api_key="k")
    run = post(chat.client, chat.space, "둘", provider_id=cloud["id"]).json()["run"]
    assert wait_run(chat.client, run["id"])["status"] == "done"
    assert "답 1" in str(other.calls[-1]) and "속생각" not in str(other.calls[-1])


def test_the_oldest_go_first_many_at_once_and_no_summary_comes_for_them(
    chat: Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def room(*_: Any) -> Room:
        return Room(prompt=20_000, history=3_000)

    monkeypatch.setattr(context_window, "room", room)
    chat.model.long = 700
    seen: list[int] = []
    for i in range(8):
        chat.say(f"질문 {i}")
        told = chat.told()
        kept = [t for t in told if t]
        seen.append(len(kept))
        assert told[len(told) - len(kept) :] == kept  # the newest
        assert len(told) == i  # every word of the conversation is there
        assert sum(map(tokens, kept)) <= 3_000
    assert seen == [0, 1, 2, 3, 4, 2, 3, 4]  # down to half, not one less at each turn
    with sqlite3.connect(chat.app.state.settings.db_file) as db:
        assert not db.execute("SELECT * FROM context_summary").fetchall()


def test_cleared_os_context_takes_the_thoughts_about_it(chat: Chat) -> None:
    run = chat.say("하나")
    chat.say("둘")
    with sqlite3.connect(chat.app.state.settings.db_file) as db:
        db.execute(
            "INSERT INTO agent_run_step (id, run_id, seq, kind, tool_name, created_at)"
            " VALUES ('s', ?, 1, 'tool_call', 'os_context', '2026-01-01')",
            (run["id"],),
        )
    assert chat.client.delete(f"{API}/perception/recent").status_code == 204
    assert chat.messages()[1]["body"] == perception.CLEARED_REPLY
    assert [body for body, _ in chat.stored()] == ["속생각 2 가"]


def test_a_tool_loop_drops_thoughts_before_results() -> None:
    page = "가" * 1_000
    messages = [Msg("user", "질문")]
    for i in range(4):
        messages.append(Msg("assistant", f"단계 {i}", thoughts=page))
        messages.append(Msg("tool", page))
    limit = sum(map(size, messages)) - 100
    bound(messages, limit, set())
    assert [bool(m.thoughts) for m in messages if m.role == "assistant"] == [False] * 3 + [True]
    assert all(m.content == page for m in messages if m.role == "tool")


def test_reasoning_is_kept_apart_from_the_text() -> None:
    hidden = Reasoning("<think>", "</think>", inside=True)
    text = "".join(map(hidden.feed, ["먼저 ", "보자</th", "ink>\n\n답", "이에요"])) + hidden.flush()
    assert (hidden.thoughts, text) == ("먼저 보자", "답이에요")
