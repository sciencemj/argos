"""Phase 5: opt-in OS perception (fake reader only), the Shortcuts webhook, and the
render_artifact canvas with its saved state."""

import asyncio
import json
import threading
import time
from collections.abc import AsyncIterator, Iterator
from typing import Any, Literal

import pytest
from fakes import Factory, FakeLLM, FakeOsPerceptionReader, answer, call
from fastapi.testclient import TestClient

from argos import perception
from argos.config import Settings
from argos.main import create_app
from argos.perception import ActiveWindow, denied, redact
from argos.runtime import Completion, Event, Msg, ToolSpec
from argos.tools import ToolDef

API = "/api/v1"
LOCAL = ("127.0.0.1", 50000)


@pytest.fixture
def app_client(settings: Settings) -> Iterator[tuple[Any, TestClient]]:
    app = create_app(settings)
    # MCP's DNS-rebinding guard only lets loopback hosts in.
    with TestClient(app, base_url="http://127.0.0.1:8000", client=LOCAL) as client:
        yield app, client


def enable(client: TestClient, **flags: Any) -> dict[str, Any]:
    config = client.get(f"{API}/perception").json()
    body = {k: config[k] for k in PerceptionKeys} | flags
    response = client.put(f"{API}/perception", json=body)
    assert response.status_code == 200, response.text
    return response.json()


PerceptionKeys = ("clipboard_enabled", "active_window_enabled", "shortcuts_enabled", "denylist")


def wait_run(client: TestClient, run_id: str) -> dict[str, Any]:
    for _ in range(300):
        run = next(r for r in client.get(f"{API}/runs").json() if r["id"] == run_id)
        if run["status"] in ("done", "error", "cancelled"):
            return run
        time.sleep(0.01)
    raise AssertionError("run did not finish")


def provider(client: TestClient, kind: str, model: str, **extra: Any) -> dict[str, Any]:
    body = {"name": f"{kind} {model}", "kind": kind, "model_id": model, **extra}
    response = client.post(f"{API}/providers", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def personal(client: TestClient) -> str:
    return next(s["id"] for s in client.get(f"{API}/spaces").json() if s["slug"] == "personal")


# Redaction and the denylist ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("key sk-ant-api03-abcdefghijklmnopqrstuv end", "api_key"),
        ("ghp_abcdefghijklmnopqrstuvwxyz0123", "github_token"),
        ("xoxb-1234567890-abcdefghij", "slack_token"),
        ("AKIAABCDEFGHIJKLMNOP", "aws_key"),
        ("AIza" + "x" * 35, "google_key"),
        ("Authorization: Bearer abc.def.ghi-jkl_mno", "bearer"),
        ("eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N", "jwt"),
        ("password = hunter2", "secret"),
        ("비밀번호: 1234abcd", "secret"),
        ("-----BEGIN RSA PRIVATE KEY-----\nMIIE\n-----END RSA PRIVATE KEY-----", "private_key"),
        ("주민번호 990101-1234567", "rrn"),
        ("카드 1234-5678-9012-3456", "card"),
        ("메일 someone@example.com 로", "email"),
        ("연락처 010-1234-5678", "phone"),
    ],
)
def test_redact_masks_secrets_and_personal_numbers(text: str, kind: str) -> None:
    out, kinds = redact(text)
    assert kind in kinds and "[REDACTED" in out
    for secret in ("hunter2", "1234abcd", "MIIE", "990101", "someone@", "5678-9012"):
        assert secret not in out


def test_redact_keeps_plain_text_and_caps_size() -> None:
    assert redact("알고리즘 과제 3번 풀이") == ("알고리즘 과제 3번 풀이", [])
    long, _ = redact("가" * (perception.MAX_CHARS + 50))
    assert len(long) == perception.MAX_CHARS + 1 and long.endswith("…")


def test_denylist_matches_names_and_bundle_ids() -> None:
    deny = perception.DEFAULT_DENYLIST
    assert denied(ActiveWindow("1Password", "com.1password.1password", "Vault"), deny)
    assert denied(ActiveWindow("키체인 접근", "com.apple.keychainaccess", ""), deny)
    assert denied(ActiveWindow("Whatever", "com.bitwarden.desktop", ""), deny)
    assert not denied(ActiveWindow("Safari", "com.apple.Safari", "Docs"), deny)
    assert denied(ActiveWindow("Slack", "com.tinyspeck.slackmacgap", ""), ["SLACK "])


# Capture -----------------------------------------------------------------------------------


def test_everything_is_off_by_default_and_capture_refuses(
    app_client: tuple[Any, TestClient],
) -> None:
    app, client = app_client
    reader = FakeOsPerceptionReader("secret clipboard")
    app.state.perception_reader = reader
    config = client.get(f"{API}/perception").json()
    assert not (
        config["clipboard_enabled"]
        or config["active_window_enabled"]
        or config["shortcuts_enabled"]
    )
    assert "1Password" in config["denylist"] and config["recent"] == []
    refused = client.post(f"{API}/perception/capture")
    assert refused.status_code == 403 and refused.json()["code"] == "perception_off"
    assert reader.reads == 0


def test_capture_redacts_skips_denylisted_apps_and_clears(
    app_client: tuple[Any, TestClient],
) -> None:
    app, client = app_client
    reader = FakeOsPerceptionReader(
        "토큰 sk-proj-abcdefghijklmnopqrstuvwx 붙여넣기",
        ActiveWindow("Safari", "com.apple.Safari", "과제 안내 - jane@example.com"),
    )
    app.state.perception_reader = reader
    enable(client, clipboard_enabled=True, active_window_enabled=True)
    item = client.post(f"{API}/perception/capture").json()
    assert item["app"] == "Safari" and not item["blocked"]
    assert "sk-proj" not in item["clipboard"] and "[REDACTED:api_key]" in item["clipboard"]
    assert "jane@" not in item["title"]
    assert set(item["redacted"]) == {"api_key", "email"}

    reader.window = ActiveWindow("1Password 8", "com.1password.1password", "Bank")
    before = reader.reads
    blocked = client.post(f"{API}/perception/capture").json()
    assert blocked["blocked"] and blocked["app"] is None and blocked["clipboard"] is None
    assert reader.reads == before  # the clipboard was never read

    recent = client.get(f"{API}/perception").json()["recent"]
    assert [r["blocked"] for r in recent] == [True, False]
    # Captures stay out of event_log (so clearing really removes them).
    log = json.dumps(client.get(f"{API}/events-log", params={"limit": 200}).json())
    assert "붙여넣기" not in log and "과제 안내" not in log
    assert client.delete(f"{API}/perception/recent").status_code == 204
    assert client.get(f"{API}/perception").json()["recent"] == []


# Shortcuts webhook -------------------------------------------------------------------------


def test_shortcut_token_rotates_and_is_shown_once(app_client: tuple[Any, TestClient]) -> None:
    app, client = app_client
    assert not client.get(f"{API}/perception").json()["has_token"]
    first = client.post(f"{API}/perception/shortcut/token").json()["token"]
    assert len(first) >= 40 and app.state.secrets.values[perception.TOKEN_KEY] == first
    config = client.get(f"{API}/perception").json()
    assert config["has_token"] and first not in json.dumps(config)
    second = client.post(f"{API}/perception/shortcut/token").json()["token"]
    assert second != first
    enable(client, shortcuts_enabled=True)
    body = {"text": "메모", "action": "note"}
    old = client.post(
        f"{API}/perception/shortcut", json=body, headers={"authorization": f"Bearer {first}"}
    )
    assert old.status_code == 401 and old.json()["code"] == "bad_token"
    new = client.post(
        f"{API}/perception/shortcut", json=body, headers={"authorization": f"Bearer {second}"}
    )
    assert new.status_code == 200, new.text
    log = json.dumps(client.get(f"{API}/events-log", params={"limit": 200}).json())
    assert first not in log and second not in log


def test_shortcut_needs_token_switch_and_this_mac(app_client: tuple[Any, TestClient]) -> None:
    app, client = app_client
    token = client.post(f"{API}/perception/shortcut/token").json()["token"]
    auth = {"authorization": f"Bearer {token}"}
    body = {"text": "할 일", "action": "task"}
    missing = client.post(f"{API}/perception/shortcut", json=body)
    assert missing.status_code == 401
    wrong = client.post(
        f"{API}/perception/shortcut", json=body, headers={"authorization": "Bearer nope"}
    )
    assert wrong.status_code == 401
    off = client.post(f"{API}/perception/shortcut", json=body, headers=auth)
    assert off.status_code == 403 and off.json()["code"] == "shortcut_off"
    enable(client, shortcuts_enabled=True)
    # Without `with`: the running app's lifespan is not started a second time.
    outside = TestClient(app, client=("203.0.113.9", 1))
    remote = outside.post(f"{API}/perception/shortcut", json=body, headers=auth)
    assert remote.status_code == 403 and remote.json()["code"] == "not_local"
    tailnet = TestClient(app, client=("100.101.102.103", 1))
    assert tailnet.post(f"{API}/perception/shortcut", json=body, headers=auth).is_success


def test_shortcut_makes_a_task_a_note_or_a_turn(app_client: tuple[Any, TestClient]) -> None:
    app, client = app_client
    token = client.post(f"{API}/perception/shortcut/token").json()["token"]
    auth = {"authorization": f"Bearer {token}"}
    enable(client, shortcuts_enabled=True)

    task = client.post(
        f"{API}/perception/shortcut",
        json={
            "text": "논문 읽기\npassword=abc123",
            "url": "https://me:pw9@arxiv.org/x?id=1&access_token=tok42",
            "action": "task",
        },
        headers=auth,
    ).json()
    assert task["space_id"] == personal(client)
    made = next(t for t in client.get(f"{API}/tasks").json() if t["id"] == task["id"])
    assert made["title"] == "논문 읽기" and "abc123" not in made["notes"]
    assert "https://arxiv.org/x?id=1&access_token=[REDACTED]" in made["notes"]
    assert "pw9" not in made["notes"] and "tok42" not in made["notes"]
    log = client.get(f"{API}/events-log", params={"object_type": "task"}).json()
    assert log[0]["actor"] == "shortcut"

    note = client.post(
        f"{API}/perception/shortcut", json={"text": "기억할 것", "action": "note"}, headers=auth
    ).json()
    memories = client.get(f"{API}/memories").json()
    assert any(m["id"] == note["id"] and m["content"] == "기억할 것" for m in memories)

    provider(client, "ollama", "qwen3")
    client.put(f"{API}/router", json={"adapter": "rule"})
    app.state.llm_factory = Factory(FakeLLM(answer("봤어요")))
    client.put(f"{API}/settings/full-auto", json={"allowed": True})
    spaces = client.get(f"{API}/spaces").json()
    here = next(s["id"] for s in spaces if s["slug"] == "today")
    client.patch(f"{API}/spaces/{here}", json={"permission_mode": "full_auto"})
    asked = client.post(
        f"{API}/perception/shortcut", json={"text": "이거 요약해 줘", "action": "ask"}, headers=auth
    ).json()
    today = next(s for s in client.get(f"{API}/spaces").json() if s["slug"] == "today")
    assert asked["space_id"] == today["id"]
    run = next(r for r in client.get(f"{API}/runs").json() if r["message_id"] == asked["id"])
    assert run["permission_mode"] == "auto_edit"  # a Shortcut may run by itself
    assert wait_run(client, run["id"])["status"] == "done"


# os_context: local runs only ---------------------------------------------------------------


def _all_db_text(settings: Settings) -> str:
    """Every cell of every table, as text: where a copy of captured context could hide.
    JSON cells are decoded (they keep Korean as \\uXXXX escapes)."""
    import sqlite3

    def readable(cell: Any) -> str:
        if isinstance(cell, str):
            try:
                return json.dumps(json.loads(cell), ensure_ascii=False)
            except ValueError:
                return cell
        return str(cell)

    with sqlite3.connect(settings.db_path) as db:
        tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        return "\n".join(
            readable(cell)
            for t in tables
            if not t.startswith(("sqlite_", "knowledge_fts"))
            for row in db.execute(f'SELECT * FROM "{t}"')
            for cell in row
        )


def test_os_context_reaches_local_runs_only_and_leaves_no_copy(
    app_client: tuple[Any, TestClient], settings: Settings
) -> None:
    app, client = app_client
    safari = ActiveWindow("Safari", "com.apple.Safari", "")
    app.state.perception_reader = FakeOsPerceptionReader("오늘 회의 메모", safari)
    enable(client, clipboard_enabled=True)
    client.post(f"{API}/perception/capture")
    client.put(f"{API}/router", json={"adapter": "rule"})
    space_id = personal(client)

    local = provider(client, "ollama", "qwen3")
    quoted = {"title": "메모 카드", "kind": "html", "code": "<p>오늘 회의 메모</p>"}
    llm = FakeLLM(
        call("os_context", {}),
        call("render_artifact", quoted, "c2"),  # a later tool call quotes it
        answer("클립보드에 '오늘 회의 메모'가 있어요"),
    )
    app.state.llm_factory = Factory(llm)
    with client.websocket_connect("/ws") as ws:
        body = {"body": "클립보드 봐 줘", "provider_id": local["id"]}
        run = client.post(f"{API}/spaces/{space_id}/messages", json=body).json()["run"]
        done = wait_run(client, run["id"])
        streamed: list[dict[str, Any]] = []
        while not any(e.get("type") == "agent.done" for e in streamed):
            streamed.append(ws.receive_json())
    assert "os_context" in {t.name for t in llm.tools[0]}
    assert "오늘 회의 메모" in str(llm.calls[1])  # the local model got the context
    result = next(s for s in done["steps"] if s["kind"] == "tool_result")["result_json"]
    assert result == {"items": 1, "kept_local": True}  # the step keeps no copy
    card = next(s for s in done["steps"] if s["tool_name"] == "render_artifact")
    saved = {"state": {"memo": "오늘 회의 메모"}, "expected_updated_at": None}
    assert client.put(f"{API}/artifacts/{card['id']}/state", json=saved).status_code == 200
    assert "오늘 회의 메모" not in json.dumps([e for e in streamed if e["type"] == "agent.step"])

    # A later cloud turn in the same space sees neither the question nor the reply.
    cloud = provider(client, "anthropic", "claude-opus-5-5", api_key="k")
    sky = FakeLLM(call("os_context", {}), answer("확인"))
    app.state.llm_factory = Factory(sky)
    body = {"body": "정리해 줘", "provider_id": cloud["id"]}
    run = client.post(f"{API}/spaces/{space_id}/messages", json=body).json()["run"]
    done = wait_run(client, run["id"])
    assert "os_context" not in {t.name for t in sky.tools[0]}
    assert "render_artifact" in {t.name for t in sky.tools[0]}
    result = next(s for s in done["steps"] if s["kind"] == "tool_result")["result_json"]
    assert result == {"error": "unknown tool os_context"}
    sent = str(sky.calls)
    assert "회의 메모" not in sent and "클립보드 봐 줘" not in sent and "정리해 줘" in sent

    # Before clearing, the reply that quoted it is in the messages and in event_log.
    assert "오늘 회의 메모" in _all_db_text(settings)
    # Clearing leaves the captured text nowhere in the database: the reply that quoted it
    # is emptied too, in the message and in its event_log entries, and so are the later
    # tool steps of that run and the state of the artifact one of them drew.
    with client.websocket_connect("/ws") as ws:
        assert client.delete(f"{API}/perception/recent").status_code == 204
        event = ws.receive_json()
    assert event["type"] == "object.updated" and event["object_type"] == "message"
    assert "오늘 회의 메모" not in _all_db_text(settings)
    bodies = [m["body"] for m in client.get(f"{API}/spaces/{space_id}/messages").json()]
    assert perception.cleared_reply() in bodies and "클립보드 봐 줘" in bodies
    assert client.get(f"{API}/artifacts/{card['id']}/state").json()["state"] is None
    # A screen still open on that artifact cannot save it back (checked under the lock).
    again = client.put(f"{API}/artifacts/{card['id']}/state", json=saved)
    assert again.status_code == 409 and again.json()["code"] == "artifact_cleared"
    assert client.get(f"{API}/artifacts/{card['id']}/state").json()["state"] is None


class GatedLLM(FakeLLM):
    """Waits after its first call (os_context) until the test opens the gate."""

    def __init__(self, *turns: Completion) -> None:
        super().__init__(*turns)
        self.gate = threading.Event()
        self.waiting = threading.Event()

    async def stream(self, messages: list[Msg], tools: list[ToolSpec]) -> AsyncIterator[Event]:
        if self.calls:
            self.waiting.set()
            await asyncio.to_thread(self.gate.wait, 5)
        async for event in super().stream(messages, tools):
            yield event


def test_clearing_reaches_a_run_still_going(
    app_client: tuple[Any, TestClient], settings: Settings
) -> None:
    """A run that read the context before "지우기" and slips past the cancel (here: the
    cancel is a no-op) calls no more tools, and keeps none of its later steps or reply."""
    app, client = app_client

    def slipped(run_id: str) -> bool:
        return False

    app.state.runner.cancel = slipped
    app.state.perception_reader = FakeOsPerceptionReader(
        "오늘 회의 메모", ActiveWindow("Safari", "com.apple.Safari", "")
    )
    enable(client, clipboard_enabled=True)
    client.post(f"{API}/perception/capture")
    client.put(f"{API}/router", json={"adapter": "rule"})
    local = provider(client, "ollama", "qwen3")
    quoted = {"title": "메모 카드", "kind": "html", "code": "<p>오늘 회의 메모</p>"}
    llm = GatedLLM(
        call("os_context", {}),
        call("os_context", {}, "c3"),  # reading again does not make the first read new
        call("render_artifact", quoted, "c2"),
        answer("클립보드에 '오늘 회의 메모'가 있어요"),
    )
    app.state.llm_factory = Factory(llm)
    body = {"body": "클립보드 봐 줘", "provider_id": local["id"]}
    space_id = personal(client)
    run = client.post(f"{API}/spaces/{space_id}/messages", json=body).json()["run"]
    assert llm.waiting.wait(5)  # it has read the context and waits for its next turn
    assert client.delete(f"{API}/perception/recent").status_code == 204
    llm.gate.set()
    done = wait_run(client, run["id"])
    assert done["status"] == "done"
    card = next(s for s in done["steps"] if s["tool_name"] == "render_artifact")
    assert card["args_json"] is None
    told = [m.content for m in llm.calls[-1] if m.role == "tool"]
    assert len(told) == 3 and all("context_cleared" in t for t in told[1:])  # refused
    bodies = [m["body"] for m in client.get(f"{API}/spaces/{space_id}/messages").json()]
    assert perception.cleared_reply() in bodies
    assert "오늘 회의 메모" not in _all_db_text(settings)

    # A run that reads after the clear is untouched.
    llm2 = FakeLLM(call("os_context", {}), answer("새로 읽었어요"))
    app.state.llm_factory = Factory(llm2)
    client.post(f"{API}/perception/capture")
    run = client.post(f"{API}/spaces/{space_id}/messages", json=body).json()["run"]
    assert wait_run(client, run["id"])["status"] == "done"
    bodies = [m["body"] for m in client.get(f"{API}/spaces/{space_id}/messages").json()]
    assert "새로 읽었어요" in bodies


@pytest.mark.parametrize("stale", ["run", "ask"])
def test_a_clear_after_the_gate_still_stops_the_write(
    app_client: tuple[Any, TestClient],
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    stale: Literal["run", "ask"],
) -> None:
    """The gate looked before "지우기" (here: a gate that never sees it); the write or the
    approval it lets through re-checks under its own write lock and does not happen."""
    app, client = app_client

    def slipped(run_id: str) -> bool:
        return False

    async def before_the_clear(
        self: Any, call: Any, tool: ToolDef, decision: Literal["run", "ask"]
    ) -> Literal["run", "ask"]:
        return decision if tool.kind == "read" else stale

    app.state.runner.cancel = slipped
    monkeypatch.setattr("argos.runner._Hooks.gate", before_the_clear)
    app.state.perception_reader = FakeOsPerceptionReader(
        "오늘 회의 메모", ActiveWindow("Safari", "com.apple.Safari", "")
    )
    enable(client, clipboard_enabled=True)
    client.post(f"{API}/perception/capture")
    client.put(f"{API}/router", json={"adapter": "rule"})
    local = provider(client, "ollama", "qwen3")
    llm = GatedLLM(
        call("os_context", {}),
        call("create_task", {"title": "오늘 회의 메모 정리"}, "c2"),
        answer("만들었어요"),
    )
    app.state.llm_factory = Factory(llm)
    space_id = personal(client)
    body = {"body": "클립보드로 할 일 만들어 줘", "provider_id": local["id"]}
    run = client.post(f"{API}/spaces/{space_id}/messages", json=body).json()["run"]
    assert llm.waiting.wait(5)
    assert client.delete(f"{API}/perception/recent").status_code == 204
    llm.gate.set()
    assert wait_run(client, run["id"])["status"] == "done"
    assert client.get(f"{API}/approvals").json() == []
    assert "오늘 회의 메모" not in _all_db_text(settings)
    if stale == "run":
        told = [m.content for m in llm.calls[-1] if m.role == "tool"]
        assert "context_cleared" in told[-1]


def test_a_run_that_read_context_asks_before_writes_and_clearing_cancels_it(
    app_client: tuple[Any, TestClient], settings: Settings
) -> None:
    app, client = app_client
    app.state.perception_reader = FakeOsPerceptionReader(
        "오늘 회의 메모", ActiveWindow("Safari", "com.apple.Safari", "")
    )
    enable(client, clipboard_enabled=True)
    client.post(f"{API}/perception/capture")
    client.put(f"{API}/router", json={"adapter": "rule"})
    local = provider(client, "ollama", "qwen3")
    llm = FakeLLM(
        call("os_context", {}),
        call("create_task", {"title": "오늘 회의 메모 정리"}, "c2"),
        answer("만들었어요"),
    )
    app.state.llm_factory = Factory(llm)
    space_id = personal(client)
    body = {"body": "클립보드로 할 일 만들어 줘", "provider_id": local["id"]}
    run = client.post(f"{API}/spaces/{space_id}/messages", json=body).json()["run"]
    # auto_edit runs writes without asking, but not in a run that read OS context.
    deadline = time.monotonic() + 5
    while not (pending := client.get(f"{API}/approvals", params={"status": "pending"}).json()):
        assert time.monotonic() < deadline
        time.sleep(0.02)
    assert pending[0]["run_id"] == run["id"]
    assert "오늘 회의 메모" in json.dumps(pending[0]["payload_json"], ensure_ascii=False)
    assert client.get(f"{API}/tasks").json() == []

    assert client.delete(f"{API}/perception/recent").status_code == 204
    done = wait_run(client, run["id"])
    assert done["status"] == "cancelled"
    approval = client.get(f"{API}/approvals").json()[0]
    assert approval["status"] == "expired" and approval["payload_json"] == {"cleared": True}
    assert client.get(f"{API}/tasks").json() == []
    assert "오늘 회의 메모" not in _all_db_text(settings)


def test_os_context_tool_refuses_a_cloud_context() -> None:
    import asyncio

    from argos.tools import OsContextArgs, ToolContext, os_context

    ctx = ToolContext(None, None, "agent:x", "s", cloud=True)  # type: ignore[arg-type]
    with pytest.raises(Exception, match="stays on this Mac"):
        asyncio.run(os_context(ctx, OsContextArgs()))


def test_mcp_never_lists_os_context_or_render_artifact(
    app_client: tuple[Any, TestClient],
) -> None:
    _, client = app_client
    headers = {"accept": "application/json, text/event-stream", "content-type": "application/json"}
    init = {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "t", "version": "1"},
    }
    for method, params in (("initialize", init), ("tools/list", {})):
        body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        response = client.post("/mcp?agent=claude", headers=headers, json=body)
        assert response.status_code == 200, response.text
    names = {t["name"] for t in response.json()["result"]["tools"]}
    assert "list_tasks" in names
    assert "os_context" not in names and "render_artifact" not in names


# render_artifact and its saved state -------------------------------------------------------


def test_render_artifact_validates_and_its_state_persists(
    app_client: tuple[Any, TestClient],
) -> None:
    app, client = app_client
    local = provider(client, "ollama", "qwen3")
    client.put(f"{API}/router", json={"adapter": "rule"})
    code = "<button onclick='argos.save({n: 1})'>+</button>"
    app.state.llm_factory = Factory(
        FakeLLM(
            call("render_artifact", {"title": "카운터", "kind": "html", "code": code}, "c1"),
            call("render_artifact", {"title": "x", "kind": "pdf", "code": "x"}, "c2"),
            answer("만들었어요"),
        )
    )
    space_id = personal(client)
    body = {"body": "카운터 만들어 줘", "provider_id": local["id"]}
    run = client.post(f"{API}/spaces/{space_id}/messages", json=body).json()["run"]
    done = wait_run(client, run["id"])
    calls = [s for s in done["steps"] if s["kind"] == "tool_call"]
    results = [s["result_json"] for s in done["steps"] if s["kind"] == "tool_result"]
    assert results[0] == {"rendered": True, "title": "카운터", "kind": "html"}
    assert results[1]["error"] == "invalid arguments"
    artifact = calls[0]["id"]
    assert calls[0]["args_json"]["code"] == code  # the code lives on the step

    empty = client.get(f"{API}/artifacts/{artifact}/state").json()
    assert empty == {"id": artifact, "state": None, "updated_at": None}
    with client.websocket_connect("/ws") as ws:
        saved = client.put(f"{API}/artifacts/{artifact}/state", json={"state": {"n": 1}})
        assert saved.status_code == 200, saved.text
        event = ws.receive_json()
    assert event["type"] == "object.created" and event["object_type"] == "artifact_state"
    first = saved.json()["updated_at"]
    second = client.put(
        f"{API}/artifacts/{artifact}/state",
        json={"state": {"n": 2}, "expected_updated_at": first},
    )
    assert second.status_code == 200, second.text
    assert client.get(f"{API}/artifacts/{artifact}/state").json()["state"] == {"n": 2}
    # A stale writer (built on the first version, or on none) can't overwrite it.
    for stale in (first, None):
        late = client.put(
            f"{API}/artifacts/{artifact}/state",
            json={"state": {"n": 99}, "expected_updated_at": stale},
        )
        assert late.status_code == 409 and late.json()["code"] == "state_conflict"
    assert client.get(f"{API}/artifacts/{artifact}/state").json()["state"] == {"n": 2}
    log = client.get(f"{API}/events-log", params={"object_type": "artifact_state"}).json()
    assert [e["kind"] for e in log] == ["object.updated", "object.created"]

    big = client.put(
        f"{API}/artifacts/{artifact}/state",
        json={"state": "x" * 70_000, "expected_updated_at": second.json()["updated_at"]},
    )
    assert big.status_code == 422 and big.json()["code"] == "artifact_state_size"
    other = calls[1]["id"]  # a render_artifact call, but not every step is an artifact
    result_step = next(s for s in done["steps"] if s["kind"] == "tool_result")["id"]
    assert client.get(f"{API}/artifacts/{result_step}/state").status_code == 404
    assert client.get(f"{API}/artifacts/nope/state").status_code == 404
    assert client.get(f"{API}/artifacts/{other}/state").status_code == 200


def test_redact_url_drops_credentials_and_keeps_the_rest() -> None:
    url = (
        "https://user:hunter2@lms.example.edu/courses/1?page=2&api_key=K1&Code=C2"
        "&sessionToken=S3#access_token=A4&x=keep"
    )
    out, kinds = perception.redact_url(url)
    for secret in ("hunter2", "user:", "K1", "C2", "S3", "A4"):
        assert secret not in out
    assert out.startswith("https://lms.example.edu/courses/1?page=2&")
    assert "x=keep" in out and {"userinfo", "url_param"} <= set(kinds)
    assert "sk-" not in perception.redact_url("https://x.io/p/sk-ant-abcdefghijklmnopqrstu")[0]
    plain = "https://example.com/a?q=비#top"
    assert perception.redact_url(plain) == (plain, [])


@pytest.mark.parametrize(
    "window",
    [
        None,  # osascript failed
        ActiveWindow("", "", ""),
        ActiveWindow("Mystery", "", "제목"),  # no bundle id: can't be told from a manager
        ActiveWindow("", "com.example.app", ""),
    ],
)
def test_clipboard_is_not_read_when_the_front_app_is_unknown(
    app_client: tuple[Any, TestClient], window: ActiveWindow | None
) -> None:
    app, client = app_client
    reader = FakeOsPerceptionReader("비밀 문구", window)
    app.state.perception_reader = reader
    enable(client, clipboard_enabled=True, active_window_enabled=True)
    item = client.post(f"{API}/perception/capture").json()
    assert item["blocked"] and item["reason"] == "unknown_app"
    assert item["clipboard"] is None and item["title"] is None and reader.reads == 0


def test_perception_management_answers_this_mac_only(app_client: tuple[Any, TestClient]) -> None:
    app, client = app_client
    token = client.post(f"{API}/perception/shortcut/token").json()["token"]
    # Without `with`: the running app's lifespan is not started a second time.
    outside = TestClient(app, client=("203.0.113.9", 1))
    config = {"clipboard_enabled": True}
    for method, path, body in (
        ("GET", "/perception", None),
        ("PUT", "/perception", config),
        ("POST", "/perception/capture", None),
        ("DELETE", "/perception/recent", None),
        ("POST", "/perception/shortcut/token", None),
    ):
        response = outside.request(method, f"{API}{path}", json=body)
        assert response.status_code == 403, (method, path)
        assert response.json()["code"] == "not_local"
    assert app.state.secrets.values[perception.TOKEN_KEY] == token  # not rotated
    assert not client.get(f"{API}/perception").json()["clipboard_enabled"]


def test_perception_refuses_cross_site_pages(app_client: tuple[Any, TestClient]) -> None:
    _, client = app_client
    for headers in (
        {"origin": "https://evil.example"},
        {"sec-fetch-site": "cross-site"},
        {"sec-fetch-site": "same-site"},  # another app on localhost:<other port>
    ):
        response = client.put(
            f"{API}/perception", json={"clipboard_enabled": True}, headers=headers
        )
        assert response.status_code == 403 and response.json()["code"] == "cross_site"
    assert not client.get(f"{API}/perception").json()["clipboard_enabled"]
    same = {"origin": "http://127.0.0.1:5273", "sec-fetch-site": "same-origin"}
    assert client.get(f"{API}/perception", headers=same).status_code == 200


def test_perception_over_tailscale_needs_a_named_user_and_never_reads_or_rotates(
    app_client: tuple[Any, TestClient],
) -> None:
    app, client = app_client
    token = client.post(f"{API}/perception/shortcut/token").json()["token"]
    phone = {"tailscale-user-login": "me@example.com"}
    denied = client.get(f"{API}/perception", headers=phone)
    assert denied.status_code == 403 and denied.json()["code"] == "remote_user"
    app.state.settings.perception_remote_users = ["me@example.com"]
    assert client.get(f"{API}/perception", headers=phone).status_code == 200
    put = client.put(f"{API}/perception", json={"clipboard_enabled": True}, headers=phone)
    assert put.status_code == 200
    assert client.delete(f"{API}/perception/recent", headers=phone).status_code == 204
    other = {"tailscale-user-login": "guest@example.com"}
    assert client.get(f"{API}/perception", headers=other).status_code == 403
    for headers in (phone, {"x-forwarded-for": "100.64.0.9"}):
        for path in ("/perception/capture", "/perception/shortcut/token"):
            response = client.post(f"{API}{path}", headers=headers)
            assert response.status_code == 403, (path, headers)
            assert response.json()["code"] == "this_mac_only"
    assert app.state.secrets.values[perception.TOKEN_KEY] == token
