"""The models a connection can run: asked of a fake provider, before and after it is saved."""

import json
from collections.abc import AsyncIterator, Callable, Iterator
from typing import Any

import httpx2
import pytest
from fastapi.testclient import TestClient

from argos.config import Settings
from argos.main import create_app
from argos.runtime import LLMError

API = "/api/v1"
Serve = Callable[[httpx2.Request], httpx2.Response]


@pytest.fixture
def app_client(settings: Settings) -> Iterator[tuple[Any, TestClient]]:
    app = create_app(settings)
    with TestClient(app) as client:
        yield app, client


def serve(app: Any, handler: Serve) -> list[httpx2.Request]:
    asked: list[httpx2.Request] = []

    def record(request: httpx2.Request) -> httpx2.Response:
        asked.append(request)
        return handler(request)

    app.state.locality.transport = httpx2.MockTransport(record)
    return asked


def probe(client: TestClient, **body: Any) -> Any:
    return client.post(f"{API}/providers/models", json=body)


def ids(body: Any) -> list[str]:
    return [m["id"] for m in body["models"]]


def test_an_openai_connection_lists_its_chat_models(app_client: tuple[Any, TestClient]) -> None:
    app, client = app_client
    rows: list[dict[str, Any]] = [
        {"id": n} for n in ("gpt-5-mini", "gpt-5", "text-embedding-3-small", "whisper-1")
    ]
    rows[0]["architecture"] = {"input_modalities": ["text", "image"]}  # OpenRouter says so
    asked = serve(app, lambda _: httpx2.Response(200, json={"data": rows}))
    found = probe(client, kind="openai", api_key="sk-typed").json()
    assert ids(found) == ["gpt-5", "gpt-5-mini"]
    assert found["complete"] and found["models"][0]["locality"] == "cloud"
    assert [m["vision"] for m in found["models"]] == [False, True]  # not said: not shown
    assert str(asked[0].url) == "https://api.openai.com/v1/models"
    assert asked[0].headers["authorization"] == "Bearer sk-typed"


def test_a_saved_connection_uses_its_key_and_puts_the_default_first(
    app_client: tuple[Any, TestClient],
) -> None:
    app, client = app_client
    rows = [{"id": "a"}, {"id": "b"}]
    asked = serve(app, lambda _: httpx2.Response(200, json={"data": rows}))
    made = client.post(
        f"{API}/providers",
        json={
            "name": "LM Studio",
            "kind": "openai",
            "base_url": "http://127.0.0.1:1234/v1",
            "model_id": "b",
            "api_key": "sk-saved",
        },
    ).json()
    found = client.get(f"{API}/providers/{made['id']}/models").json()
    assert ids(found) == ["b", "a"] and found["error"] is None
    # Editing it without typing the key again.
    probe(client, kind="openai", base_url="http://127.0.0.1:1234/v1", provider_id=made["id"])
    assert [r.headers["authorization"] for r in asked] == ["Bearer sk-saved"] * 2
    assert client.get(f"{API}/providers/nope/models").status_code == 404


def test_a_list_that_fails_leaves_the_default_and_says_why(
    app_client: tuple[Any, TestClient],
) -> None:
    app, client = app_client

    def down(_: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("refused")

    serve(app, down)
    assert probe(client, kind="openai").json()["code"] == "models_unreachable"
    made = client.post(
        f"{API}/providers", json={"name": "O", "kind": "openai", "model_id": "gpt-5"}
    ).json()
    found = client.get(f"{API}/providers/{made['id']}/models").json()
    assert (ids(found), found["error"], found["complete"]) == (
        ["gpt-5"],
        "models_unreachable",
        False,
    )
    serve(app, lambda _: httpx2.Response(401, json={}))
    assert probe(client, kind="openai", api_key="bad").json()["code"] == "models_auth"
    serve(app, lambda _: httpx2.Response(200, text="<html>"))
    assert probe(client, kind="openai").json()["code"] == "models_unreachable"
    assert probe(client, kind="openai", base_url="file:///x").json()["code"] == "bad_url"


def test_ollama_marks_the_models_that_run_in_the_cloud(client: TestClient) -> None:
    found = probe(client, kind="ollama").json()
    where = {m["id"]: m["locality"] for m in found["models"]}
    assert where["qwen3:32b"] == "device" and where["gpt-oss:120b-cloud"] == "cloud"


def test_anthropic_lists_by_display_name(app_client: tuple[Any, TestClient]) -> None:
    app, client = app_client
    row = {
        "id": "claude-opus-5-6",
        "display_name": "Claude Opus 5.6",
        "type": "model",
        "created_at": "2026-01-01T00:00:00Z",
        "capabilities": {"image_input": {"supported": True}},
    }
    page = {"data": [row], "has_more": False, "first_id": None, "last_id": None}
    asked = serve(app, lambda _: httpx2.Response(200, json=page))
    found = probe(client, kind="anthropic", api_key="sk-ant").json()
    assert [(m["id"], m["label"]) for m in found["models"]] == [
        ("claude-opus-5-6", "Claude Opus 5.6")
    ]
    assert found["models"][0]["vision"]
    assert asked[0].url.path == "/v1/models" and "sk-ant" in asked[0].headers["authorization"]
    serve(app, lambda _: httpx2.Response(401, json={"type": "error", "error": {}}))
    assert probe(client, kind="anthropic", api_key="bad").json()["code"] == "models_auth"
    assert probe(client, kind="anthropic").json()["code"] == "models_auth"  # no key at all


def test_strata_is_asked_only_on_this_mac_or_my_network(
    app_client: tuple[Any, TestClient],
) -> None:
    app, client = app_client
    body = {"data": [{"id": "Inkling-2-Mini"}]}
    asked = serve(app, lambda _: httpx2.Response(200, json=body))
    found = probe(client, kind="strata").json()
    assert ids(found) == ["Inkling-2-Mini"] and "low" in found["models"][0]["efforts"]
    assert str(asked[0].url) == "http://127.0.0.1:8080/v1/models"
    away = probe(client, kind="strata", base_url="https://example.com/v1")
    assert away.json()["code"] == "strata_address" and len(asked) == 1


def test_the_agent_clis(app_client: tuple[Any, TestClient]) -> None:
    app, client = app_client
    claude = probe(client, kind="claude_code").json()
    assert "sonnet" in ids(claude) and not claude["complete"]  # any full name works too

    ran: list[list[str]] = []
    catalog = {
        "models": [
            {"slug": "gpt-6-sol", "display_name": "GPT-6-Sol", "visibility": "list"},
            {"slug": "codex-auto-review", "display_name": "Review", "visibility": "hide"},
        ]
    }

    async def codex(argv: list[str], stdin: str) -> AsyncIterator[str]:
        ran.append(argv)
        yield json.dumps(catalog)

    app.state.cli_runner = codex
    found = probe(client, kind="codex").json()
    assert [(m["id"], m["label"]) for m in found["models"]] == [("gpt-6-sol", "GPT-6-Sol")]
    assert ran == [["codex", "debug", "models"]]

    async def missing(argv: list[str], stdin: str) -> AsyncIterator[str]:
        raise LLMError("codex is not installed")
        yield ""

    app.state.cli_runner = missing
    assert probe(client, kind="codex").json()["code"] == "models_unreachable"
