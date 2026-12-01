"""Settings API for in-app MLX models: the catalog, downloads, picking one as the inbox
classifier and deleting it (fake MLX backend and fake Hugging Face)."""

from collections.abc import Iterator
from typing import Any

import httpx2 as httpx
import pytest
from fastapi.testclient import TestClient
from test_local_mlx import KEY, FakeBackend, FakeHub, everything

from argos import local_mlx
from argos.classifier import MlxClassifier
from argos.config import Settings
from argos.main import create_app

API = "/api/v1/settings"


@pytest.fixture
def mac(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(local_mlx, "platform_ready", lambda: True)
    monkeypatch.setattr(local_mlx, "_installed", everything)


@pytest.fixture
def app(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as client:
        state = state_of(client)
        state.mlx.backend = FakeBackend()
        state.mlx_downloads._transport = httpx.MockTransport(FakeHub().handle)  # pyright: ignore[reportPrivateUsage]
        yield client


def state_of(client: TestClient) -> Any:
    return client.app.state  # type: ignore[attr-defined]


def models(app: TestClient) -> dict[str, dict[str, Any]]:
    return {m["key"]: m for m in app.get(f"{API}/mlx").json()["models"]}


def download(app: TestClient) -> None:
    assert app.post(f"{API}/mlx/{KEY}/download").status_code == 202
    state = state_of(app)
    portal: Any = app.portal
    portal.call(state.mlx_downloads.wait, KEY)


def test_off_a_mac_the_catalog_says_why(app: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(local_mlx, "platform_ready", lambda: False)
    body = app.get(f"{API}/mlx").json()
    assert body["available"] is False and "Apple Silicon" in body["reason"]
    assert {m["key"] for m in body["models"]} == {"lfm3-1.7b", "qwen3.5-2b", "tev1-0.8b", "tev1-4b"}
    assert all(not m["supported"] for m in body["models"])
    refused = app.post(f"{API}/mlx/{KEY}/download")
    assert refused.status_code == 422
    assert app.post(f"{API}/mlx/nope/download").status_code == 404


def test_download_pick_and_delete(app: TestClient, mac: None) -> None:
    assert models(app)[KEY]["state"] == "absent"
    picked = app.put(f"{API}/classifier", json={"provider": "mlx", "model": KEY})
    assert picked.status_code == 422  # not downloaded yet
    download(app)
    assert models(app)[KEY]["state"] == "ready"

    picked = app.put(f"{API}/classifier", json={"provider": "mlx", "model": KEY})
    assert picked.status_code == 200, picked.text
    assert (picked.json()["provider"], picked.json()["enabled"]) == ("mlx", True)
    state = state_of(app)
    assert isinstance(state.classifier, MlxClassifier)
    assert models(app)[KEY]["active"] is True
    assert app.get(f"{API}/classifier").json()["provider"] == "mlx"  # saved

    gone = app.delete(f"{API}/mlx/{KEY}")
    assert gone.status_code == 200 and gone.json()["state"] == "absent"
    assert state.classifier is None  # turned off, not pointing at missing files
    assert app.get(f"{API}/classifier").json()["model"] == ""


def test_hermes_only_from_the_environment(app: TestClient) -> None:
    refused = app.put(f"{API}/classifier", json={"provider": "hermes", "model": "x"})
    assert refused.status_code == 422
    unknown = app.put(f"{API}/classifier", json={"provider": "mlx", "model": "gpt-9"})
    assert unknown.status_code == 422
