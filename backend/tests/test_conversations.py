from pathlib import Path
from typing import Any

from fakes import Factory, FakeLLM, answer, call
from fastapi.testclient import TestClient
from test_agents import API, post, provider, set_router, space, wait_run

from argos.config import Settings
from argos.main import create_app


def test_conversations_in_a_space_keep_their_own_history(settings: Settings) -> None:
    app: Any = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        provider(client, "ollama", "qwen3")
        set_router(client, adapter="rule")
        target = space(client, "os")["id"]
        decide = {"question": "어느 쪽?", "rationale": "r", "options": ["가", "나"]}
        llm = FakeLLM(
            answer("a1"),
            answer("a2"),
            call("ask_decision", decide),
            answer("a3"),
            answer("a4"),
        )
        app.state.llm_factory = Factory(llm)

        def send(body: str, **extra: Any) -> dict[str, Any]:
            response = post(client, target, body, **extra)
            assert response.status_code == 201, response.text
            wait_run(client, response.json()["run"]["id"])
            return response.json()["message"]

        def shown(**params: str) -> list[str]:
            rows = client.get(f"{API}/spaces/{target}/messages", params=params).json()
            return [m["body"] for m in rows]

        send("기본 대화 글")
        root = send("새 주제", new_thread=True)
        assert root["thread_id"] == root["id"]
        assert "기본 대화 글" not in str(llm.calls[1])

        send("이어서", thread_id=root["id"])
        assert "새 주제" in str(llm.calls[2]) and "기본 대화 글" not in str(llm.calls[2])
        assert shown() == ["기본 대화 글", "a1"]
        assert shown(thread=root["id"])[:3] == ["새 주제", "a2", "이어서"]
        threads = client.get(f"{API}/spaces/{target}/threads").json()
        assert [(t["id"], t["title"]) for t in threads] == [
            (root["id"], "새 주제"),
            ("default", "기본 대화"),  # messages without a thread are still there
        ]
        assert shown(thread="default") == shown()
        assert client.get(f"{API}/messages/{root['id']}").json()["thread_id"] == root["id"]
        assert client.get(f"{API}/messages/nope").status_code == 404
        for thread, count in ((root["id"], 2), ("default", 1)):
            params = {"space_id": target, "thread": thread}
            assert len(client.get(f"{API}/runs", params=params).json()) == count

        # A decision asked in a conversation is answered in that conversation.
        approval = client.get(f"{API}/approvals", params={"status": "pending"}).json()[0]
        asking = client.get(f"{API}/messages/{approval['message_id']}").json()
        assert (asking["body"], asking["thread_id"]) == ("이어서", root["id"])
        body = {"approve": True, "choice": "가"}
        resolved = client.post(f"{API}/approvals/{approval['id']}/resolve", json=body)
        assert resolved.status_code == 200, resolved.text
        assert any("선택: 가" in m for m in shown(thread=root["id"]))
        assert shown() == ["기본 대화 글", "a1"]

        assert post(client, target, "x", thread_id="nope").status_code == 404


def test_health_says_when_a_v03_database_is_there(settings: Settings, tmp_path: Path) -> None:
    with TestClient(create_app(settings)) as client:
        assert client.get(f"{API}/health").json()["legacy_db"] is False
        (tmp_path / "argos.db").write_bytes(b"")
        assert client.get(f"{API}/health").json()["legacy_db"] is True
