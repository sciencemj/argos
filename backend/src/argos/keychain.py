"""API keys. The macOS keychain (via `keyring`) in the app, a dict in tests. Keys are
never read from the environment: a provider has a key only when the user saved one."""

import asyncio
from typing import Protocol

SERVICE = "Argos"


class SecretStore(Protocol):
    async def get(self, key: str) -> str | None: ...
    async def set(self, key: str, value: str) -> None: ...
    async def delete(self, key: str) -> None: ...


class KeyringStore:
    # keyring blocks (the keychain may show a prompt): run it off the event loop.
    async def get(self, key: str) -> str | None:
        import keyring

        return await asyncio.to_thread(keyring.get_password, SERVICE, key)

    async def set(self, key: str, value: str) -> None:
        import keyring

        await asyncio.to_thread(keyring.set_password, SERVICE, key, value)

    async def delete(self, key: str) -> None:
        import keyring
        from keyring.errors import PasswordDeleteError

        try:
            await asyncio.to_thread(keyring.delete_password, SERVICE, key)
        except PasswordDeleteError:
            pass  # nothing saved


class MemoryStore:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    async def get(self, key: str) -> str | None:
        return self.values.get(key)

    async def set(self, key: str, value: str) -> None:
        self.values[key] = value

    async def delete(self, key: str) -> None:
        self.values.pop(key, None)


def provider_key(provider_id: str) -> str:
    return f"provider:{provider_id}"
