import asyncio
from collections.abc import Iterator
from pathlib import Path

import httpx2
import pytest
from fastapi.testclient import TestClient

from argos.config import Settings
from argos.db import Base, make_engine
from argos.main import create_app
from argos.providers import LocalityProbe

# What the fake Ollama server has: local models, and one that runs on ollama.com.
FAKE_OLLAMA_MODELS = [
    {"name": "qwen3:latest"},
    {"name": "qwen3:32b"},
    {"name": "slow:latest"},
    {"name": "tev1:0.8b"},
    {"name": "gpt-oss:120b-cloud", "remote_host": "https://ollama.com:443"},
]


def fake_ollama(request: httpx2.Request) -> httpx2.Response:
    if request.url.path == "/api/tags":
        return httpx2.Response(200, json={"models": FAKE_OLLAMA_MODELS})
    return httpx2.Response(404)


@pytest.fixture(autouse=True)
def no_real_ollama(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every app in tests talks to a fake Ollama server (model list only; /v1/systemone
    answers 404) instead of a real one; a test installs its own transport to change that."""
    monkeypatch.setattr(
        "argos.main.LocalityProbe",
        lambda: LocalityProbe(transport=httpx2.MockTransport(fake_ollama)),
    )


@pytest.fixture(autouse=True)
def no_real_os_reader(monkeypatch: pytest.MonkeyPatch) -> None:
    """No test runs pbpaste or osascript: the app gets an empty fake reader."""
    from fakes import FakeOsPerceptionReader

    monkeypatch.setattr("argos.main.MacReader", FakeOsPerceptionReader)


async def _create_schema(url: str) -> None:
    engine = make_engine(url)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    await engine.dispose()


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    # _env_file=None: a developer's backend/.env never leaks into tests.
    config = Settings(
        _env_file=None,  # pyright: ignore[reportCallIssue]
        data_dir=tmp_path,
        db_path=tmp_path / "test.db",
        secret_backend="memory",
    )
    asyncio.run(_create_schema(config.db_url))
    return config


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as test_client:
        yield test_client
