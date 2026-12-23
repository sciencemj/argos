"""Claude API sign-in through Anthropic's `ant` CLI (`ant auth login`). The CLI keeps the
tokens under its own config folder and the SDK refreshes them; Argos stores none."""

import asyncio
import os
import shutil
from collections.abc import Awaitable, Callable

from anthropic.lib.credentials import CredentialsFile

from argos.runtime import LLMError

LOGIN = ["ant", "auth", "login"]
# An ambient key would make the CLI report or replace the wrong sign-in.
_STRIPPED = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")


def credentials() -> CredentialsFile:
    """The CLI's active profile, checked now: raises LLMError when it cannot sign a call."""
    try:
        profile = CredentialsFile()
        profile()
    except Exception as exc:  # no profile, an ended sign-in, unreadable files
        raise LLMError("not signed in with ant: run `ant auth login`") from exc
    return profile


async def _run(argv: list[str]) -> int:
    env = {k: v for k, v in os.environ.items() if k not in _STRIPPED}
    process = await asyncio.create_subprocess_exec(
        *argv,
        env=env,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        return await process.wait()
    finally:
        if process.returncode is None:  # Argos is closing while the browser still waits
            process.kill()


class AntLogin:
    """One browser sign-in at a time; `ant` itself gives up after five minutes."""

    def __init__(self, run: Callable[[list[str]], Awaitable[int]] = _run) -> None:
        self.run = run
        self.running = False
        self.failed = False

    def installed(self) -> bool:
        return shutil.which("ant") is not None

    async def signed_in(self) -> bool:
        try:
            await asyncio.to_thread(credentials)  # may refresh the token over the network
        except LLMError:
            return False
        return True

    async def login(self) -> None:
        try:
            self.failed = await self.run(LOGIN) != 0
        except OSError:
            self.failed = True
        finally:
            self.running = False
