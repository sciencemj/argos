import ipaddress
from functools import cached_property
from pathlib import Path
from typing import Literal

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="ARGOS_", extra="ignore")

    # Loopback only: other devices reach Argos through `tailscale serve`, never directly.
    host: str = "127.0.0.1"
    port: int = 8000
    # Everything Argos writes lives here; relative paths below resolve inside it.
    data_dir: Path = Path("data")
    # Not v0.3's argos.db: the AI OS rebuild starts from an empty database.
    db_path: Path = Path("argos-os.db")
    timezone: str = "Asia/Seoul"
    # Seconds between re-cancelling jobs that ignore cancellation at shutdown.
    shutdown_grace: float = 10.0
    # Browser origins allowed on /ws besides loopback pages, exactly as the browser sends
    # them, e.g. ["https://my-mac.tailnet-name.ts.net"] for phone access via tailscale serve.
    ws_allowed_origins: list[str] = []
    # API keys: the macOS keychain, or "memory" (tests; nothing persists).
    secret_backend: Literal["keyring", "memory"] = "keyring"
    # Spaces without their own mode run agents with this one.
    permission_mode: Literal["ask", "auto_edit", "full_auto"] = "auto_edit"
    # A tool approval nobody answers is refused after this many seconds.
    approval_timeout: float = 24 * 3600
    # Seconds the router model may take before the rule router decides instead.
    router_timeout: float = 8.0
    # Seconds between idle checks of the in-app MLX model.
    idle_check_interval: float = 15.0
    # Tool rounds per agent turn.
    max_tool_steps: int = 8
    # Hours between background Dreaming runs (local models only); 0 = off. The app's
    # setting (Today) overrides it.
    dream_interval_hours: float = 0.0
    # Seconds between checks whether a Dreaming run is due.
    dream_check_interval: float = 60.0

    @field_validator("host")
    @classmethod
    def _loopback_only(cls, value: str) -> str:
        if value != "localhost" and not ipaddress.ip_address(value).is_loopback:
            raise ValueError("Argos binds to loopback only (use tailscale serve for remote)")
        return value

    @cached_property
    def db_file(self) -> Path:
        return self.db_path if self.db_path.is_absolute() else self.data_dir / self.db_path

    @property
    def db_url(self) -> str:
        return f"sqlite+aiosqlite:///{self.db_file}"


settings = Settings()
