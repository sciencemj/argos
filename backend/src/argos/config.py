from functools import cached_property
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from argos.providers import ProviderConfig


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="ARGOS_", extra="ignore")

    host: str = "127.0.0.1"
    port: int = 8000
    # Everything Argos writes lives here; relative paths below are inside it. The desktop
    # app sets ~/Library/Application Support/Argos, a checkout keeps backend/data.
    data_dir: Path = Path("data")
    db_path: Path = Path("argos.db")
    # The built frontend (frontend/dist). When set, the backend serves the app itself on
    # its own port (the desktop app); in development Vite serves it instead.
    static_dir: Path | None = None
    # Set by the desktop app: starting at login registers the app, not `make dev`.
    desktop_app: Path | None = None
    vault_path: Path | None = None
    # Demo areas/channels loaded into an empty database on first run (PLAN §9).
    seed_path: Path = Path("seed.example.toml")
    timezone: str = "Asia/Seoul"
    language: Literal["ko", "en"] = "ko"
    # Address other devices use to reach Argos (e.g. the Tailscale serve URL); links such as
    # the calendar feed use it instead of whatever address the browser happened to open.
    public_url: str | None = None
    # Phone access through Tailscale serve (PLAN Phase 14). The path on the tailnet address
    # (the root stays free for other services); accounts allowed in (changed in the app,
    # the first is this Mac's own account); serve again at start when `remote_autostart`.
    remote_path: str = "/argos"
    remote_allowed: list[str] = []
    remote_autostart: bool = False
    # What serve forwards to; unset = this server. `make dev` points it at Vite.
    remote_target: str | None = None
    tailscale_bin: str | None = None  # unset: PATH, then Tailscale.app's CLI
    # "Today" lists open tasks that are overdue or due within this many days.
    due_soon_days: int = 3
    # Kanban warns (never blocks) when In Progress holds more cards than this.
    wip_limit: int = 3

    # Inbox classifier (PLAN §9: model is the user's choice; empty = classification off).
    # mlx: a catalog model run inside Argos (local_mlx.py, Apple Silicon only).
    classifier_provider: Literal["ollama", "hermes", "mlx"] = "ollama"
    classifier_model: str = ""
    # A chat model that writes task/event titles when classifier_model is a decision
    # model (those only pick answers). Empty = the title is the text minus its dates.
    classifier_title_model: str = ""
    # "parallel": both models fit in memory, the title is written alongside the decision.
    # "sequential": they do not; the suggestion comes first, the title after it.
    classifier_title_mode: Literal["parallel", "sequential"] = "parallel"
    # Whether classifier_model is a decision model, recorded when the app saves it (it
    # cannot write, so it never summarizes; providers.classifier_writer). None: not
    # known yet (.env, or saved before this was recorded) until the app asks Ollama
    # at start (api.settle_classifier_kind); nothing is summarized until then.
    classifier_decision: bool | None = None
    # What classifier_decision was learned about (classifier.classifier_target: engine,
    # connection, address, model). Set by the app, not .env: a decision whose target is
    # not the classifier's current one counts as not known (classifier.apply_overrides).
    classifier_decision_target: tuple[str, str, str, str] | None = None
    # hermes: read on every start. ollama: only the first start reads it, to create the
    # default model provider (PLAN Phase 20); after that the app's provider settings rule.
    classifier_base_url: str | None = None  # default per provider, see classifier.py
    classifier_api_key: SecretStr | None = None  # Hermes needs one; never logged
    classifier_timeout: float = 60.0
    # The model provider the Ollama classifier uses (app setting; None = the default one).
    classifier_provider_id: str | None = None
    # Snapshot of the model_provider rows, keys included, loaded at startup and whenever
    # they change (providers.load_providers). Not configurable from the environment.
    model_providers: tuple[ProviderConfig, ...] = Field(default=(), exclude=True)
    # Thinking models (e.g. qwen3.5) can reason for minutes before answering; a one-line
    # classification does not need it. Unset = "none" for ollama, omitted for hermes.
    classifier_reasoning_effort: Literal["none", "low", "medium", "high"] | None = None
    # Suggestions at or above this confidence are applied without asking, but only for
    # the types listed in classifier_auto_apply (empty by default: always ask).
    classifier_threshold: float = 0.85
    # In-app MLX models (classifier_provider "mlx"): where downloads go, how long an
    # unused model stays in memory, MLX's buffer cache cap, and the Hugging Face host.
    mlx_models_dir: Path = Path("models")
    mlx_idle_unload: float = 60.0
    mlx_cache_limit_mb: int = 256
    mlx_hf_endpoint: str = "https://huggingface.co"
    classifier_auto_apply: list[Literal["task", "event"]] = []

    # Agents (PLAN Phase 5). The default agent is changed in the app (app_setting).
    default_agent: str = "hermes"
    hermes_base_url: str = "http://127.0.0.1:8642/v1"
    # API_SERVER_KEY; unset: read from Hermes' own .env (hermes_home) when it is there.
    hermes_api_key: SecretStr | None = None
    hermes_home: Path = Path.home() / ".hermes"
    hermes_model: str = "hermes-agent"
    claude_bin: str = "claude"
    codex_bin: str = "codex"
    # "app-server": JSON-RPC, token streaming, persistent threads (experimental protocol);
    # "exec": the older one-shot `codex exec --json`, kept as a fallback.
    codex_mode: Literal["app-server", "exec"] = "app-server"
    # Codex's home for Argos runs: only auth.json is linked from the user's ~/.codex, so
    # their config and MCP servers stay out and Argos threads stay out of their history.
    codex_home: Path = Path("codex-home")
    codex_auth: Path = Path.home() / ".codex" / "auth.json"
    # Plan usage (PLAN Phase 9): read every few minutes (0 turns the timer off). Claude's
    # comes with the login Claude Code saved (Keychain on a Mac, else claude_dir).
    claude_dir: Path = Path.home() / ".claude"
    # Antigravity CLI (`agy`): MCP servers through `agy mcp`, user skills in
    # <antigravity_dir>/skills/<name>/SKILL.md (what `agy` itself reads).
    antigravity_bin: str = "agy"
    antigravity_dir: Path = Path.home() / ".gemini" / "config"
    # Antigravity IDE (the app): it reads <antigravity_ide_dir>/mcp_config.json, which Argos
    # edits itself (only the `argos` entry), and skills in <antigravity_ide_dir>/skills. Often
    # both are symlinks into antigravity_dir; then the IDE and the CLI share one setup.
    antigravity_ide_dir: Path = Path.home() / ".gemini" / "antigravity"
    usage_poll_minutes: int = 5

    # Empty working directory for Claude Code/Codex chat runs: they get Argos tools only.
    agent_workspace: Path = Path("agent-workspace")
    agent_timeout: float = 300.0  # seconds before a chat run is stopped
    # Native harness (v0.2): the folder its file tools work in unless a coding thread
    # names a project, and when it asks before running a tool (a channel may override).
    argos_workspace: Path = Path("workspace")
    permission_mode: Literal["auto_edit", "ask"] = "auto_edit"
    # Longest a run waits for a tool approval before treating it as rejected (0: forever).
    approval_timeout: float = 86400.0
    # ask_agent: how deep agents may delegate to each other (1: no nested asks).
    max_agent_depth: int = 2
    # Coding jobs (PLAN Phase 6, §9: allowed directories are the user's choice). A job
    # may only write inside one of these roots; without --dir it gets a fresh folder in
    # the first one.
    # iCloud calendars over CalDAV (PLAN 7b). The Apple ID is set in the app; the
    # app-specific password is kept in the macOS Keychain.
    caldav_url: str = "https://caldav.icloud.com/"
    caldav_write_calendar: str = "Argos"  # the only calendar Argos writes to
    caldav_poll_minutes: int = 10

    # Obsidian vault (PLAN Phase 8). Usually picked in the settings screen; the daily
    # notes folder defaults to the vault's own Daily Notes setting.
    vault_path: Path | None = None
    vault_daily_folder: str | None = None
    vault_daily_days: int = 14  # open tasks in daily notes older than this are left out
    vault_backup_dir: Path = Path("vault-backups")

    # Debates (PLAN Phase 10): the whole debate must end within this many seconds.
    debate_budget_seconds: int = 900

    # Proactive notices and reviews (PLAN Phase 11). Messenger delivery goes through
    # `hermes send` and is turned on in the settings screen.
    notify_interval_minutes: int = 15  # 0 turns the checks off
    notify_digest_hour: int = 9  # daily roundups (stale inbox, undated tasks) after this hour
    # Morning digest (PLAN Phase 15b): an agent writes the day's briefing into #today
    # (and the messenger) once after this hour. Off until the user turns it on.
    morning_digest_enabled: bool = False
    morning_digest_hour: int = 7
    morning_digest_agent: str = ""  # agent name; empty: the default agent
    notify_hermes_target: str | None = None  # e.g. "discord" or "discord:#general"
    # Dreaming (v0.3): hours between background reflections that propose ideas for the
    # Today page (dreaming.py); 0 turns it off. The settings screen can override it.
    dream_interval_hours: int = 4
    # LMS notices at least this long (characters) get an AI summary; 0 turns it off.
    lms_summary_min_chars: int = 300
    # Canvas access-token sync (PLAN Phase 17): minutes between syncs; 0 turns it off.
    lms_poll_minutes: int = 15
    hermes_bin: str = "hermes"
    inbox_stale_hours: int = 24
    undated_after_days: int = 3
    backlog_stale_days: int = 14
    weekly_review_weekday: int = 6  # Monday 0 … Sunday 6
    weekly_review_hour: int = 20
    review_embed_model: str | None = None  # Ollama embedding model; None: find one installed
    backup_keep: int = 14  # daily database backups kept in data/backups
    auto_backup: bool = True
    backup_dir: Path = Path("backups")

    job_roots: list[Path] = [Path("jobs")]
    job_concurrency: int = 1  # jobs running at once; the rest wait as "queued"
    job_timeout: float = 1800.0
    job_max_budget_usd: float = 2.0  # Claude jobs stop past this API-cost estimate
    context_limit: int = 4000  # characters of channel context sent with each run
    # Characters of a course's LMS notices/assignments added to that context (0: none).
    lms_context_limit: int = 6000
    dm_session_idle_hours: float = 6.0  # a DM message after this long starts a new conversation
    attachment_max_mb: int = 25  # per file attached to a chat message

    @model_validator(mode="after")
    def _inside_data_dir(self) -> "Settings":
        """Relative data paths are inside data_dir, whatever the working directory."""
        for name in (
            "db_path",
            "codex_home",
            "agent_workspace",
            "argos_workspace",
            "vault_backup_dir",
            "backup_dir",
            "mlx_models_dir",
        ):
            path: Path = getattr(self, name)
            if not path.is_absolute():
                setattr(self, name, self.data_dir / path)
        self.job_roots = [p if p.is_absolute() else self.data_dir / p for p in self.job_roots]
        if self.hermes_api_key is None:
            self.hermes_api_key = _hermes_key(self.hermes_home / ".env")
        return self

    @property
    def attachments_dir(self) -> Path:
        """Chat attachments by id. Fixed inside data_dir: the desktop app opens them there."""
        return self.data_dir / "attachments"

    @property
    def mcp_url(self) -> str:
        return f"http://{self.host}:{self.port}/mcp"

    @property
    def db_url(self) -> str:
        return f"sqlite+aiosqlite:///{self.db_path}"

    @cached_property
    def zoneinfo(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)


def _hermes_key(env_file: Path) -> SecretStr | None:
    """Hermes keeps its API server key in its own .env; read it (never written, never
    logged) so a fresh install needs no copy of it."""
    try:
        lines = env_file.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    for line in lines:
        key, sep, value = line.partition("=")
        if sep and key.strip() == "API_SERVER_KEY" and value.strip():
            return SecretStr(value.strip().strip("\"'"))
    return None


settings = Settings()
