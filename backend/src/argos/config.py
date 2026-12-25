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
    # Tailnet logins (Tailscale-User-Login via tailscale serve) that may see and change the
    # OS perception settings from another device. Capture and token rotation stay on this Mac.
    perception_remote_users: list[str] = []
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
    # In-app MLX chat always takes the most likely token instead of its maker's sampling:
    # the same question gives the same answer (comparisons, benchmarks).
    mlx_greedy: bool = False
    # Tool rounds per agent turn.
    max_tool_steps: int = 50
    # Hours between background Dreaming runs (local models only); 0 = off. The app's
    # setting (Today) overrides it.
    dream_interval_hours: float = 0.0
    # Seconds between checks whether a Dreaming run is due.
    dream_check_interval: float = 60.0
    # Seconds between checks for follow-up questions that are due.
    follow_up_tick: float = 30.0
    # Seconds between scans of uploads, linked folders and the Obsidian vault for changes
    # (uploads and "지금 색인" index right away); 0 = only then.
    knowledge_scan_interval: float = 300.0
    # Folders a space may link (and the vault) must lie under one of these; empty = the
    # user's home folder.
    knowledge_roots: list[Path] = []
    knowledge_max_upload_mb: int = 100
    # Files per linked folder or vault beyond this are not indexed (a runaway guard).
    knowledge_max_files: int = 5000
    # Where in-app MLX embedding models are downloaded from (a mirror can stand in).
    hf_endpoint: str = "https://huggingface.co"
    # The calendar connector's CalDAV server (iCloud; another CalDAV server works too).
    caldav_url: str = "https://caldav.icloud.com"
    # Seconds between checks whether an enabled connector is due a sync.
    connector_check_interval: float = 60.0
    # Seconds between automation passes (event_log reads; cron rules fire once a minute).
    automation_tick: float = 5.0
    # Seconds before an event rule may fire again (a runaway guard).
    automation_cooldown: float = 60.0
    # Web Push: the VAPID "sub" claim, and the push services a subscription may point at
    # (host or its subdomains; https only).
    vapid_subject: str = "mailto:argos@users.noreply.github.com"
    push_hosts: list[str] = [
        "fcm.googleapis.com",
        "push.services.mozilla.com",
        "push.apple.com",
        "notify.windows.com",
    ]
    # Seconds between notifier passes (approval notices, the daily briefing).
    notify_tick: float = 15.0
    # Daily SQLite backups in data_dir/backups; the newest `backup_keep` stay (the app's
    # setting overrides it).
    backup_keep: int = 14
    backup_interval_hours: float = 24.0
    # The built frontend, served on the API's port (the desktop app); None in development.
    static_dir: Path | None = None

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
