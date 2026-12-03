"""Claude Code and Codex as model connections (beside URL ones and 이 Mac (MLX)):
default chat picks their models and runs through their own adapters."""

import stat
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from argos import agents, api, providers
from argos.agents import ClaudeSDKAdapter, ModelChoice, build_adapter, local_target
from argos.config import Settings
from argos.harness import HarnessRun
from argos.main import create_app
from argos.models import Agent, AgentBackend
from argos.runner import chat_agent

real_cli_models = api.cli_models  # before conftest's autouse fake replaces it


def fake_cli(tmp_path: Path, name: str) -> str:
    path = tmp_path / name
    path.write_text("#!/bin/sh\nexit 0\n")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return str(path)


@pytest.fixture
def config(settings: Settings, tmp_path: Path) -> Settings:
    return settings.model_copy(
        update={
            "claude_bin": fake_cli(tmp_path, "claude"),
            "codex_bin": str(tmp_path / "no-codex"),  # not installed
        }
    )


@pytest.fixture
def client(config: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(config)) as c:
        yield c


def runner_row() -> Agent:
    return Agent(name="_chat", display_name="Argos", backend=AgentBackend.NATIVE)


def test_default_chat_on_claude_code_runs_its_adapter(client: TestClient) -> None:
    r = client.put(
        "/api/v1/settings/chat",
        json={"provider_id": "claude-code", "model": "opus", "effort": "high"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["provider_name"], body["resolved_model"]) == ("Claude Code", "opus")
    assert (body["provider_kind"], body["effort_supported"], body["problem"]) == (
        "claude_code",
        True,
        None,
    )
    chat: dict[str, str | None] = {"provider_id": "claude-code", "model": "opus", "effort": "high"}
    agent, effort = chat_agent(runner_row(), chat)
    assert (agent.backend, agent.provider_id, agent.model, effort) == (
        AgentBackend.CLAUDE_CODE,
        None,
        "opus",
        "high",
    )


def test_no_model_picked_is_the_clis_own_default(client: TestClient) -> None:
    body = client.put("/api/v1/settings/chat", json={"provider_id": "claude-code"}).json()
    assert (body["provider_name"], body["resolved_model"]) == ("Claude Code", "기본 모델")


def test_a_cli_that_is_not_installed_says_so(client: TestClient) -> None:
    body = client.put("/api/v1/settings/chat", json={"provider_id": "codex"}).json()
    assert body["problem"] is not None and "명령을 찾을 수 없어요" in body["problem"]


def test_reasoning_effort_reaches_the_cli_adapter(config: Settings) -> None:
    agent, effort = chat_agent(
        runner_row(), {"provider_id": "claude-code", "model": "opus", "effort": "medium"}
    )
    adapter = build_adapter(agent, config, harness=HarnessRun(effort=effort))
    assert isinstance(adapter, ClaudeSDKAdapter)
    raw: Any = adapter
    assert (raw._model, raw._effort) == ("opus", "medium")
    assert local_target(agent, config) == (providers.CLAUDE_PROVIDER, "opus")


async def test_chat_models_list_the_signed_in_clis(
    config: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def claude(settings: Settings) -> list[ModelChoice]:
        return [ModelChoice("opus", "Opus"), ModelChoice("sonnet", "sonnet")]

    async def codex(settings: Settings) -> list[ModelChoice]:
        raise AssertionError("not installed: never asked")

    monkeypatch.setattr(agents, "claude_models", claude)
    monkeypatch.setattr(agents, "codex_models", codex)
    models, errors = await real_cli_models(config)
    assert [(m.provider_id, m.model, m.label) for m in models] == [
        ("claude-code", "opus", "Opus"),
        ("claude-code", "sonnet", None),
    ]
    assert errors == []
    installed = config.model_copy(update={"codex_bin": config.claude_bin})

    async def signed_out(settings: Settings) -> list[ModelChoice]:
        raise agents.AgentUnavailable("Codex 로그인 정보가 없어요")

    monkeypatch.setattr(agents, "codex_models", signed_out)
    _, errors = await real_cli_models(installed)
    assert errors == ["Codex: Codex 로그인 정보가 없어요"]


def test_codex_exec_mode_honors_the_picked_effort(config: Settings, tmp_path: Path) -> None:
    exec_mode = config.model_copy(
        update={"codex_bin": fake_cli(tmp_path, "codex"), "codex_mode": "exec"}
    )
    agent, effort = chat_agent(
        runner_row(), {"provider_id": "codex", "model": "gpt-5", "effort": "high"}
    )
    raw: Any = build_adapter(agent, exec_mode, harness=HarnessRun(effort=effort))
    assert 'model_reasoning_effort="high"' in raw._argv
    plain: Any = build_adapter(agent, exec_mode)  # nothing picked: low, as before
    assert 'model_reasoning_effort="low"' in plain._argv


async def test_a_codex_model_list_error_is_reported_not_empty(
    config: Settings, tmp_path: Path
) -> None:
    """model/list answering with a JSON-RPC error (signed out, old CLI) is an error the
    model picker shows, never an empty list that looks like success."""
    server = tmp_path / "codex-app-server"
    server.write_text(
        "#!/bin/sh\n"
        'echo \'{"id":1,"result":{}}\'\n'
        'echo \'{"id":2,"error":{"code":-32603,"message":"not signed in"}}\'\n'
    )
    server.chmod(server.stat().st_mode | stat.S_IEXEC)
    auth = tmp_path / "auth" / "auth.json"
    auth.parent.mkdir()
    auth.write_text("{}")
    codex = config.model_copy(
        update={
            "codex_bin": str(server),
            "codex_home": tmp_path / "codex-home",
            "codex_auth": auth,
        }
    )
    with pytest.raises(agents.AgentUnavailable, match="not signed in"):
        await agents.codex_models(codex)
