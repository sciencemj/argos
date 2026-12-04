import asyncio
import socket
import subprocess
import threading
import time
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from argos.config import Settings
from argos.db import KNOWLEDGE_FTS_DDL, NOTE_FTS_DDL, Base, make_engine, make_sessionmaker
from argos.main import create_app

SEED_EXAMPLE = Path(__file__).parents[1] / "seed.example.toml"


async def _create_schema(url: str) -> None:
    engine = make_engine(url)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.execute(text(NOTE_FTS_DDL))
        await conn.execute(text(KNOWLEDGE_FTS_DDL))
    await engine.dispose()


@pytest.fixture(autouse=True)
def no_real_cli_models(monkeypatch: pytest.MonkeyPatch) -> None:
    """The chat model list asks the Claude Code and Codex CLIs for theirs; no test starts
    the developer's signed-in CLIs. Tests of that patch api.cli_models again."""
    from argos import api

    async def none(config: Settings) -> tuple[list[Any], list[str]]:
        return [], []

    monkeypatch.setattr(api, "cli_models", none)


@pytest.fixture(autouse=True)
def no_real_ollama_probe(monkeypatch: pytest.MonkeyPatch) -> None:
    """App start asks Ollama what an unrecorded classifier model is; no test reaches a
    real Ollama. Tests of that patch classifier.probe_decision again."""
    from argos import classifier

    async def unknown(settings: Settings) -> bool | None:
        return None

    monkeypatch.setattr(classifier, "probe_decision", unknown)


@pytest.fixture(autouse=True)
def no_real_launchd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No test may touch the developer's ~/Library/LaunchAgents or launchctl (an
    uninstall test once removed the real dev service). Tests that check them patch
    these again with their own fakes."""
    from argos import ops

    class Missing:
        returncode, stdout, stderr = 113, "", "not loaded"

    def launchctl(*_args: str) -> Missing:
        return Missing()

    def plist_path(label: str = ops.LABEL) -> Path:
        return tmp_path / "LaunchAgents" / f"{label}.plist"

    monkeypatch.setattr(ops, "_launchctl", launchctl)
    monkeypatch.setattr(ops, "plist_path", plist_path)


@pytest.fixture(autouse=True)
def no_real_tailscale(monkeypatch: pytest.MonkeyPatch) -> None:
    """No test may run the developer's Tailscale CLI (it would change their serve
    config). tests/test_remote.py installs a fake with tailscale_bin set."""
    from argos import remote

    def run(args: list[str], timeout: float) -> object:
        raise OSError("no Tailscale in tests")

    def find_cli(settings: Settings) -> str | None:
        return settings.tailscale_bin

    monkeypatch.setattr(remote, "_run", run)
    monkeypatch.setattr(remote, "find_cli", find_cli)


@pytest.fixture(autouse=True)
def no_real_agent_tools(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No test may run the developer's claude/codex/hermes CLIs: an uninstall test once
    removed the real Argos MCP entries. tests/test_onboarding.py puts fakes in tmp_path."""
    from argos import onboarding

    real = onboarding._run  # pyright: ignore[reportPrivateUsage]

    def run(args: list[str], timeout: float = 20) -> subprocess.CompletedProcess[str]:
        if not Path(args[0]).resolve().is_relative_to(tmp_path.resolve()):
            raise OSError("no real agent CLI in tests")
        return real(args, timeout)

    monkeypatch.setattr(onboarding, "_run", run)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    # _env_file=None: tests must not pick up the developer's backend/.env (keys, models).
    # caldav_poll_minutes=0: no background calendar sync; tests call it themselves.
    config = Settings(
        _env_file=None,  # pyright: ignore[reportCallIssue]
        db_path=tmp_path / "test.db",
        seed_path=SEED_EXAMPLE,
        caldav_poll_minutes=0,
        lms_poll_minutes=0,  # no LMS token sync (it reads the Keychain); tests run it
        usage_poll_minutes=0,  # no Codex polling; Claude usage read from a temp folder
        notify_interval_minutes=0,  # tests run notification passes themselves
        dream_interval_hours=0,  # no background dreaming; tests call Dreamer.dream
        auto_backup=False,
        backup_dir=tmp_path / "backups",
        claude_dir=tmp_path / "claude",
        antigravity_dir=tmp_path / "gemini" / "config",  # never the developer's ~/.gemini
        antigravity_ide_dir=tmp_path / "gemini" / "antigravity",
        hermes_home=tmp_path / "hermes",  # not the developer's Hermes key
        data_dir=tmp_path / "data",
    )
    asyncio.run(_create_schema(config.db_url))
    return config


@pytest.fixture
async def session(settings: Settings) -> AsyncIterator[AsyncSession]:
    engine = make_engine(settings.db_url)
    async with make_sessionmaker(engine)() as s:
        yield s
    await engine.dispose()


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as c:
        yield c


# A real uvicorn server on a free port, for MCP over HTTP (tests/test_mcp.py and others).
@pytest.fixture
def server(settings: Settings) -> Iterator[str]:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    config = uvicorn.Config(
        create_app(settings), host="127.0.0.1", port=port, log_level="warning", ws="none"
    )
    uv = uvicorn.Server(config)
    thread = threading.Thread(target=uv.run, daemon=True)
    thread.start()
    deadline = time.time() + 10
    while not uv.started:
        if time.time() > deadline:
            raise RuntimeError("uvicorn did not start")
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    uv.should_exit = True
    thread.join(timeout=5)
