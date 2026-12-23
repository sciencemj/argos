"""Strata (a local OpenAI-compatible engine): its connection kind and model listing."""

import asyncio
from pathlib import Path
from typing import Any

import httpx2
from fastapi.testclient import TestClient

from argos.config import Settings
from argos.keychain import MemoryStore
from argos.main import create_app
from argos.models import ModelProvider
from argos.providers import make_llm_factory
from argos.runtime import MlxLocalRuntime, OpenAIChatLLM

API = "/api/v1"


def test_lists_the_loaded_model_of_a_strata_server(settings: Settings, tmp_path: Path) -> None:
    asked: list[str] = []

    def serve(request: httpx2.Request) -> httpx2.Response:
        asked.append(str(request.url))
        if request.url.port == 9:
            raise httpx2.ConnectError("refused")
        return httpx2.Response(200, json={"data": [{"id": "Inkling-2-Mini"}]})

    app = create_app(settings)
    with TestClient(app) as client:
        app.state.locality.transport = httpx2.MockTransport(serve)
        found = client.get(f"{API}/strata/models")
        assert found.json() == {"models": ["Inkling-2-Mini"]}
        assert asked == ["http://127.0.0.1:8080/v1/models"]
        down = client.get(f"{API}/strata/models", params={"base_url": "http://127.0.0.1:9/v1"})
        assert down.json()["code"] == "strata_unreachable"
        away = client.get(f"{API}/strata/models", params={"base_url": "https://example.com/v1"})
        assert away.json()["code"] == "strata_address"
        assert len(asked) == 2  # an address outside my network is never asked
        made = client.post(
            f"{API}/providers",
            json={"name": "Strata", "kind": "strata", "model_id": "Inkling-2-Mini"},
        )
        assert made.status_code == 201
        assert made.json()["locality"] == "device"


def test_a_strata_connection_sends_its_thinking_depth() -> None:
    provider = ModelProvider(
        name="Strata",
        kind="strata",
        base_url=None,
        model_id="Muse-Glimmer",
        locality="device",
        config_json={"reasoning_effort": "low"},
    )

    async def build() -> Any:
        return await make_llm_factory(MemoryStore(), MlxLocalRuntime())(provider, "Muse-Glimmer")

    llm = asyncio.run(build())
    assert isinstance(llm, OpenAIChatLLM)
    assert llm.reasoning_effort == "low"
    assert str(llm.client.base_url) == "http://127.0.0.1:8080/v1/"
