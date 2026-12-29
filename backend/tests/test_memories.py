"""Saved memories in use: what a turn is told of them, and how `recall` finds them."""

import sqlite3
from collections.abc import Iterator
from typing import Any

import pytest
from fakes import Factory, FakeLLM, answer
from fastapi.testclient import TestClient
from test_agents import API, post, provider, set_router, space, wait_run

from argos.config import Settings
from argos.context_window import tokens
from argos.main import create_app
from argos.runtime import MEMORIES, Msg
from argos.tools import MEMORY_NOTE, RecallArgs, ToolContext, recall, search_words


class Home:
    def __init__(self, app: Any, client: TestClient) -> None:
        self.app, self.client = app, client
        self.local = provider(client, "ollama", "qwen3")
        self.cloud = provider(client, "anthropic", "claude-opus-5-5", api_key="k")
        set_router(client, adapter="rule")
        self.space: str = space(client, "work")["id"]
        self.secret: str = space(client, "secret", private=True)["id"]

    def save(self, content: str, space_id: str | None = None) -> str:
        body = {"content": content, "space_id": space_id}
        return self.client.post(f"{API}/memories", json=body).json()["id"]

    def ask(self, body: str = "안녕?", cloud: bool = False, where: str = "") -> list[Msg]:
        """What the model was sent."""
        llm = FakeLLM(answer("네"))
        self.app.state.llm_factory = Factory(llm)
        chosen = (self.cloud if cloud else self.local)["id"]
        run = post(self.client, where or self.space, body, provider_id=chosen).json()["run"]
        done = wait_run(self.client, run["id"])
        assert done["status"] == "done", done
        return llm.calls[0]

    def sources(self) -> list[str]:
        """Of the stored messages, oldest first."""
        with sqlite3.connect(self.app.state.settings.db_file) as db:
            return [s for (s,) in db.execute("SELECT sources FROM message ORDER BY rowid")]

    def recall(self, query: str) -> list[str]:
        async def look() -> list[str]:
            ctx = ToolContext(self.app.state.sessionmaker, self.app.state.hub, "agent:t", "")
            return [m["content"] for m in await recall(ctx, RecallArgs(query=query))]

        assert self.client.portal is not None
        return self.client.portal.call(look)


@pytest.fixture
def home(settings: Settings) -> Iterator[Home]:
    app = create_app(settings)
    with TestClient(app) as client:
        yield Home(app, client)


def test_a_turn_is_told_the_memories_behind_its_question(home: Home) -> None:
    before = home.ask()
    assert MEMORIES not in str(before)  # none: no block
    home.save("커피는\n디카페인")
    home.save("과제는 금요일까지", home.space)
    home.save("비밀 코드명", home.secret)  # another space's
    old = home.save("아침형 인간")
    assert home.client.patch(f"{API}/memories/{old}", json={"status": "retracted"}).is_success
    sent = home.ask("뭐 마실까?")
    said = sent[-1].content
    assert said.startswith(
        f"뭐 마실까?\n\n{MEMORIES}\n- 과제는 금요일까지\n- 커피는 디카페인]\n\n(Now: "
    )
    # Only there: a new memory leaves the system prompt and earlier messages as they were.
    assert sent[0].content == before[0].content
    assert MEMORIES not in str([m.content for m in sent[:-1]])


def test_the_newest_that_fit_are_told_whole(home: Home) -> None:
    home.save("가장 오래된 기억")
    for i in range(12):
        home.save(f"기억 {i} " + "가" * 40)
    home.save("너무 긴 기억 " + "나" * 500)
    said = home.ask()[-1].content
    note = said[said.index(MEMORIES) : said.index("\n\n(Now: ")]
    assert tokens(note) <= MEMORY_NOTE
    lines = [line for line in note.splitlines() if line.startswith("- ")]
    assert lines[:2] == [f"- 기억 {i} " + "가" * 40 for i in (11, 10)]
    assert len(lines) < 13 and "너무 긴" not in note
    assert note.endswith("`recall` finds them.]")


def test_a_private_memory_is_told_only_in_its_own_space(home: Home) -> None:
    home.save("공개 기억")
    home.save("비밀 기억", home.secret)
    # A memory used everywhere that was said in the private space.
    with sqlite3.connect(home.app.state.settings.db_file) as db:
        db.execute(
            "UPDATE memory SET scope = 'main', source_space_id = ? WHERE content = '비밀 기억'",
            (home.secret,),
        )
    said = home.ask(where=home.secret)[-1]
    assert "비밀 기억" in said.content and home.secret in (said.sources or ())
    for cloud in (False, True):
        said = home.ask("또 있어?", cloud=cloud)[-1]
        assert "공개 기억" in said.content and "비밀" not in said.content
        assert home.secret not in (said.sources or ())
        assert all(home.secret not in s for s in home.sources()[-2:])
    assert "또 있어?" in str(home.ask(cloud=True))  # a cloud model chosen later sees all of it
    assert home.recall("비밀") == ["비밀 기억"]


def test_a_space_counts_as_it_is_now(home: Home) -> None:
    home.save("비밀 기억", home.secret)
    with sqlite3.connect(home.app.state.settings.db_file) as db:
        db.execute("UPDATE memory SET scope = 'main'")

    def private(space_id: str, value: bool) -> None:
        url = f"{API}/spaces/{space_id}"
        assert home.client.patch(url, json={"private": value}).is_success

    assert "비밀 기억" not in home.ask()[-1].content
    private(home.secret, False)
    assert "비밀 기억" in home.ask()[-1].content
    private(home.secret, True)
    assert "비밀 기억" not in home.ask()[-1].content
    private(home.space, True)  # another private space is not its own either
    assert "비밀 기억" not in home.ask()[-1].content


def test_a_sensitive_memory_is_still_told_on_this_mac(home: Home) -> None:
    home.save("공개 기억")
    with sqlite3.connect(home.app.state.settings.db_file) as db:
        db.execute("UPDATE memory SET sources = '[\"local\"]'")
    assert "공개 기억" in home.ask()[-1].content
    assert "공개 기억" not in home.ask(cloud=True)[-1].content


@pytest.mark.parametrize(
    ("query", "words"),
    [
        ("이름은", ["이름"]),
        ("내 이름이 뭐야", ["이름", "뭐야"]),
        ("도서관에서는 커피를", ["도서관", "커피"]),
        ("what is OS", ["what", "OS"]),
        ("집은", ["집은"]),
        ("집", ["집"]),
        ("?!", []),
    ],
)
def test_the_words_to_look_for(query: str, words: list[str]) -> None:
    assert search_words(query) == words


def test_recall_finds_by_words_the_best_first(home: Home) -> None:
    for content in ("이름: 민수", "고양이 이름: 나비", "고양이는 두 마리", "할인 100%"):
        home.save(content)
    assert home.recall("이름은") == ["고양이 이름: 나비", "이름: 민수"]
    assert home.recall("고양이의 이름은 뭐야?") == [
        "고양이 이름: 나비",
        "고양이는 두 마리",
        "이름: 민수",
    ]
    assert home.recall("강아지") == []
    assert home.recall("") == home.recall("%") and len(home.recall("")) == 4
