from collections.abc import Iterator
from typing import Any, cast

import httpx2
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from argos import classifier, providers, summarizer
from argos.classifier import ClassifierError, OllamaModel, list_ollama_models
from argos.config import Settings
from argos.main import create_app

INSTALLED = [
    OllamaModel("qwen3.5:9b-mlx", remote=False, parameter_size=None),
    OllamaModel("gpt-oss:20b-cloud", remote=True, parameter_size="20.9B"),
    OllamaModel("tev1:4b", remote=False, parameter_size="4.2B", decision=True),
]


@pytest.fixture
def ollama(monkeypatch: pytest.MonkeyPatch) -> list[OllamaModel]:
    installed = list(INSTALLED)

    async def fake(settings: Settings, *, decision: bool = False) -> list[OllamaModel]:
        return installed

    monkeypatch.setattr(classifier, "list_ollama_models", fake)
    return installed


def app_client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as client:
        yield client


def test_lists_installed_models(client: TestClient, ollama: list[OllamaModel]) -> None:
    body = client.get("/api/v1/settings/classifier/models").json()
    assert body["reachable"] is True
    assert [(m["name"], m["remote"], m["decision"]) for m in body["models"]] == [
        ("qwen3.5:9b-mlx", False, False),
        ("gpt-oss:20b-cloud", True, False),
        ("tev1:4b", False, True),
    ]


def test_unreachable_ollama(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    async def down(settings: Settings, *, decision: bool = False) -> list[OllamaModel]:
        raise ClassifierError("connection refused")

    monkeypatch.setattr(classifier, "list_ollama_models", down)
    body = client.get("/api/v1/settings/classifier/models").json()
    assert body["reachable"] is False
    assert "Ollama" in body["error"]


def test_pick_model_persists_across_restart(settings: Settings, ollama: Any) -> None:
    for client in app_client(settings):
        assert client.get("/api/v1/settings/classifier").json()["source"] == "none"
        picked = client.put("/api/v1/settings/classifier", json={"model": "qwen3.5:9b-mlx"})
        assert picked.json().pop("provider_id")  # the default provider (Phase 20)
        assert {k: v for k, v in picked.json().items() if k != "provider_id"} == {
            "provider": "ollama",
            "model": "qwen3.5:9b-mlx",
            "source": "app",
            "enabled": True,
            "title_model": "",
            "title_mode": "parallel",
        }
        assert client.get("/api/v1/config").json()["classifier_enabled"] is True

    for client in app_client(settings):  # restart: the choice comes back from the DB
        current = client.get("/api/v1/settings/classifier").json()
        assert (current["model"], current["enabled"]) == ("qwen3.5:9b-mlx", True)
        off = client.put("/api/v1/settings/classifier", json={"model": None}).json()
        assert (off["source"], off["enabled"]) == ("none", False)

    env_model = settings.model_copy(update={"classifier_model": "qwen3.5:9b-mlx"})
    for client in app_client(env_model):  # "off" in the app beats a model in .env
        assert client.get("/api/v1/settings/classifier").json()["enabled"] is False


def test_language_persists_across_restart(settings: Settings) -> None:
    for client in app_client(settings):
        response = client.put("/api/v1/settings/language", json={"language": "en"})
        assert response.status_code == 200
        app = cast(FastAPI, client.app)
        assert cast(Settings, app.state.settings).language == "en"
        assert cast(Settings, app.state.runner.settings).language == "en"

    for client in app_client(settings):
        app = cast(FastAPI, client.app)
        assert cast(Settings, app.state.settings).language == "en"
        assert client.put("/api/v1/settings/language", json={"language": "fr"}).status_code == 422


def test_env_model_is_reported(settings: Settings) -> None:
    env_model = settings.model_copy(update={"classifier_model": "qwen3.5:9b-mlx"})
    for client in app_client(env_model):
        assert client.get("/api/v1/settings/classifier").json()["source"] == "env"


def test_rejects_models_not_installed(client: TestClient, ollama: Any) -> None:
    bad = client.put("/api/v1/settings/classifier", json={"model": "llama9:404b"})
    assert bad.status_code == 422
    assert client.get("/api/v1/settings/classifier").json()["enabled"] is False


async def test_list_ollama_models_filters_embedding_models(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tags: dict[str, Any] = {
        "models": [
            {
                "name": "gpt-oss:20b-cloud",
                "remote_host": "https://ollama.com:443",
                "capabilities": ["completion"],
                "details": {"parameter_size": "20.9B"},
            },
            {"name": "embeddinggemma:300m", "capabilities": ["embedding"], "details": {}},
            {"name": "qwen3.5:9b-mlx", "capabilities": ["completion", "thinking"], "details": {}},
            {"name": "old-ollama-model", "details": {}},  # no capabilities field: keep
            {"name": "nimble:9b", "capabilities": ["decision"], "details": {}},
        ]
    }
    seen: list[str] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(str(request.url))
        return httpx2.Response(200, json=tags)

    real = httpx2.AsyncClient
    monkeypatch.setattr(
        classifier.httpx2,
        "AsyncClient",
        lambda **kw: real(transport=httpx2.MockTransport(handler), **kw),  # pyright: ignore
    )
    models = await list_ollama_models(Settings(classifier_base_url="http://ollama.test/v1"))
    assert [m.name for m in models] == ["old-ollama-model", "qwen3.5:9b-mlx", "gpt-oss:20b-cloud"]
    assert seen == ["http://ollama.test/api/tags"]
    # Decision models classify but cannot chat: only the classifier list has them.
    with_decision = await list_ollama_models(
        Settings(classifier_base_url="http://ollama.test/v1"), decision=True
    )
    assert [m.name for m in with_decision if m.decision] == ["nimble:9b"]


def test_title_model_for_a_decision_classifier(settings: Settings, ollama: Any) -> None:
    for client in app_client(settings):
        picked = client.put(
            "/api/v1/settings/classifier",
            json={"model": "tev1:4b", "title_model": "qwen3.5:9b-mlx"},
        ).json()
        assert (picked["model"], picked["title_model"]) == ("tev1:4b", "qwen3.5:9b-mlx")
        assert picked["title_mode"] == "parallel"
        sequential = client.put(
            "/api/v1/settings/classifier", json={"model": "tev1:4b", "title_mode": "sequential"}
        ).json()
        assert (sequential["title_model"], sequential["title_mode"]) == (
            "qwen3.5:9b-mlx",
            "sequential",
        )
        app = cast(FastAPI, client.app)
        assert cast(Settings, app.state.settings).classifier_title_model == "qwen3.5:9b-mlx"
        # Changing only the classifier keeps the saved title model.
        kept = client.put("/api/v1/settings/classifier", json={"model": "tev1:4b"}).json()
        assert kept["title_model"] == "qwen3.5:9b-mlx"
        decision = client.put(
            "/api/v1/settings/classifier", json={"model": "tev1:4b", "title_model": "tev1:4b"}
        )
        assert decision.status_code == 422  # a decision model cannot write titles

    for client in app_client(settings):  # restart: comes back from the DB
        current = client.get("/api/v1/settings/classifier").json()
        assert (current["title_model"], current["title_mode"]) == ("qwen3.5:9b-mlx", "sequential")
        cleared = client.put(
            "/api/v1/settings/classifier", json={"model": "tev1:4b", "title_model": ""}
        ).json()
        assert cleared["title_model"] == ""


def test_summaries_follow_the_saved_classifier(settings: Settings, ollama: Any) -> None:
    """Off: no summaries. A chat model: itself, never a title model left from before.
    A decision model: its title model, or no summaries (never the decision model)."""
    with TestClient(create_app(settings)) as client:
        app = cast(FastAPI, client.app)

        def writer() -> str | None:
            chat = summarizer.classifier_chat(cast(Settings, app.state.settings))
            return chat[1] if chat else None

        def put(body: dict[str, Any]) -> dict[str, Any]:
            r = client.put("/api/v1/settings/classifier", json=body)
            assert r.status_code == 200, r.text
            return r.json()

        put({"model": "tev1:4b", "title_model": "qwen3.5:9b-mlx"})
        assert writer() == "qwen3.5:9b-mlx"
        assert app.state.summarizer.model == "qwen3.5:9b-mlx"
        # A chat model clears the decision model's title model and writes itself.
        assert put({"model": "gpt-oss:20b-cloud"})["title_model"] == ""
        assert writer() == "gpt-oss:20b-cloud"
        put({"model": "tev1:4b", "title_model": "qwen3.5:9b-mlx"})
        put({"model": None})  # off: the title model stays saved but writes nothing
        assert writer() is None
        assert app.state.summarizer is None
        put({"model": "tev1:4b", "title_model": ""})
        assert writer() is None  # a decision model alone never summarizes
        assert app.state.summarizer is None


def test_writer_when_not_known_whether_decision() -> None:
    """.env, or saved before Argos recorded it: no writer until the app finds out (a
    legacy Tev1 is never asked to summarize, a stale title model never used)."""
    base = Settings(_env_file=None, classifier_model="m")  # pyright: ignore[reportCallIssue]
    titled = base.model_copy(update={"classifier_title_model": "t"})
    assert providers.classifier_writer(base) == ""
    assert providers.classifier_writer(titled) == ""
    assert providers.classifier_writer(titled, if_unknown="m") == "m"  # default chat
    hermes = titled.model_copy(update={"classifier_provider": "hermes"})
    assert providers.classifier_writer(hermes) == "m"  # Hermes only chats
    off = base.model_copy(update={"classifier_model": "", "classifier_title_model": "t"})
    assert providers.classifier_writer(off) == ""
    chat = base.model_copy(update={"classifier_decision": False, "classifier_title_model": "t"})
    assert providers.classifier_writer(chat) == "m"
    alone = base.model_copy(update={"classifier_decision": True})
    assert providers.classifier_writer(alone) == ""
