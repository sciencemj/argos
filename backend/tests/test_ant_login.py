"""Signing in with the `ant` CLI: a fake profile folder, never the developer's own."""

import asyncio
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from argos.ant_login import AntLogin, credentials
from argos.config import Settings
from argos.main import create_app
from argos.models import ModelProvider
from argos.providers import make_llm_factory
from argos.runtime import AnthropicLLM, LLMError, MlxLocalRuntime


@pytest.fixture
def profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("ANTHROPIC_CONFIG_DIR", str(tmp_path / "anthropic"))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-from-the-environment")
    monkeypatch.delenv("ANTHROPIC_PROFILE", raising=False)
    return tmp_path / "anthropic"


def sign_in(folder: Path) -> None:
    for name, body in (
        ("configs", {"authentication": {"type": "user_oauth"}}),
        ("credentials", {"access_token": "fake-token"}),
    ):
        (folder / name).mkdir(parents=True, exist_ok=True)
        file = folder / name / "default.json"
        file.write_text(json.dumps(body))
        file.chmod(0o600)


def test_the_connection_uses_the_sign_in_and_only_at_anthropic(profile: Path) -> None:
    provider = ModelProvider(
        id="p",
        kind="anthropic",
        base_url="https://elsewhere.example",
        config_json={"auth": "ant"},
    )
    build = make_llm_factory(None, MlxLocalRuntime())  # type: ignore[arg-type]

    async def go() -> None:
        with pytest.raises(LLMError, match="ant auth login"):
            await build(provider, "claude-opus-5-6")
        sign_in(profile)
        llm = await build(provider, "claude-opus-5-6")
        assert isinstance(llm, AnthropicLLM)
        assert str(llm.client.base_url).rstrip("/") == "https://api.anthropic.com"
        assert llm.client.api_key is None
        assert credentials()().token == "fake-token"

    asyncio.run(go())


def test_logging_in_from_the_app(
    settings: Settings, profile: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        ran: list[list[str]] = []

        async def run(argv: list[str]) -> int:
            ran.append(argv)
            sign_in(profile)
            return 0

        app.state.ant = AntLogin(run)

        def installed(_self: AntLogin) -> bool:
            return True

        monkeypatch.setattr(AntLogin, "installed", installed)
        assert client.get("/api/v1/anthropic/login").json()["signed_in"] is False
        client.post("/api/v1/anthropic/login")
        status = client.get("/api/v1/anthropic/login").json()
        assert status == {"installed": True, "signed_in": True, "running": False, "failed": False}
        assert ran == [["ant", "auth", "login"]]
