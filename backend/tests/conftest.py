import asyncio
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event

from argos import services
from argos.config import Settings
from argos.db import Base, make_engine
from argos.main import create_app
from argos.models import UNKNOWN
from argos.providers import LocalityProbe

SOURCED = [m.class_ for m in Base.registry.mappers if hasattr(m.class_, "sources")]
_unknown: list[str] = []


def _written(_mapper: Any, _connection: Any, row: Any) -> None:
    if row.sources is None or UNKNOWN in row.sources:
        _unknown.append(f"{type(row).__name__}: {services.snapshot(row)}")


for _model in SOURCED:
    event.listen(_model, "before_insert", _written)
    event.listen(_model, "before_update", _written)


@pytest.fixture(autouse=True)
def every_text_has_sources(request: pytest.FixtureRequest) -> Iterator[None]:
    """Fails any test in which Argos stored a text without saying where it came from
    (privacy.py). `unknown_sources` marks the tests in which that is right."""
    _unknown.clear()
    yield
    if request.node.get_closest_marker("unknown_sources") is None:
        assert not _unknown, "stored without sources"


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
def korean(monkeypatch: pytest.MonkeyPatch) -> None:
    """The language is the process's: every test starts in Korean and leaves it so. One in
    English calls `i18n.set_language("en")` (with a client: after the app started)."""
    monkeypatch.setattr("argos.i18n._language", "ko")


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


@pytest.fixture(autouse=True)
def no_real_memory_pressure(monkeypatch: pytest.MonkeyPatch) -> None:
    """This Mac's memory never decides a test; one that is about it sets `mlx.pressure`."""
    monkeypatch.setattr("argos.main.memory_pressure", lambda: None)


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
