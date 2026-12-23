"""What v0.3 left behind (`argos.db` and its keychain items), read for the first-run
setup. Nothing here writes: the database is opened read-only and the old keychain items
are only read, so going back to v0.3 finds everything as it was."""

import asyncio
import hashlib
import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

# v0.3's keychain services: (service, account) → secret.
CALDAV_SERVICE = "Argos iCloud CalDAV"  # account: Apple ID
LMS_SERVICE = "Argos LMS access token"  # account: LMS origin
PROVIDER_SERVICE = "Argos model provider API key"  # account: provider id


class LegacyKeys(Protocol):
    async def get(self, service: str, account: str) -> str | None: ...


class KeyringLegacyKeys:
    async def get(self, service: str, account: str) -> str | None:
        import keyring
        from keyring.errors import KeyringError

        try:
            return await asyncio.to_thread(keyring.get_password, service, account)
        except KeyringError:  # the user said no to the keychain prompt, or it is locked
            return None


class NoLegacyKeys:
    async def get(self, service: str, account: str) -> str | None:
        return None


@dataclass(frozen=True)
class OldProvider:
    id: str
    name: str
    kind: str  # a kind this version has
    base_url: str
    model_id: str | None  # the chat model, if this connection was the one chosen
    has_key: bool


@dataclass(frozen=True)
class OldDeadline:
    """A deadline v0.3 pushed for an LMS assignment."""

    href: str
    uid: str
    calendar_url: str
    calendar: str
    title: str
    due_at: datetime | None
    lms_id: str  # v0.3's hash of (account, "assignment", course, assignment)


@dataclass
class Legacy:
    caldav_username: str | None = None
    split_spaces: bool = True
    push_tasks: bool = True
    lms_url: str | None = None
    lms_user: str | None = None
    lms_account: str | None = None
    providers: list[OldProvider] = field(default_factory=list[OldProvider])
    deadlines: list[OldDeadline] = field(default_factory=list[OldDeadline])


def lms_key(account_id: str | None, kind: str, course: str, external_id: str) -> str:
    """v0.3's id of an LMS item, to tell that a new task is the same assignment."""
    raw = json.dumps([account_id, kind, course, external_id], ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def _rows(path: Path, sql: str) -> Iterator[sqlite3.Row]:
    uri = path.resolve().as_uri()
    try:
        db = sqlite3.connect(f"{uri}?mode=ro", uri=True)
        db.execute("SELECT 1 FROM sqlite_master").fetchone()
    except sqlite3.OperationalError:
        # A WAL database without its -shm file cannot be opened read-only as it is.
        db = sqlite3.connect(f"{uri}?mode=ro&immutable=1", uri=True)
    with closing(db):
        db.row_factory = sqlite3.Row
        yield from db.execute(sql).fetchall()


def _value(stored: Any) -> Any:
    """A JSON column has numeric affinity: a bare number comes back as a number."""
    return json.loads(stored) if isinstance(stored, str) else stored


def _provider(row: sqlite3.Row, settings: dict[str, Any]) -> OldProvider | None:
    kind, base_url = str(row["kind"]), str(row["base_url"]).rstrip("/")
    if kind == "google":  # no Google kind here: Gemini speaks the OpenAI API at this path
        kind, base_url = "openai", f"{base_url}/v1beta/openai"
    if kind not in {"ollama", "openai", "anthropic"}:
        return None
    chosen = settings.get("chat_provider_id") == row["id"]
    return OldProvider(
        id=str(row["id"]),
        name=str(row["name"]),
        kind=kind,
        base_url=base_url,
        model_id=(settings.get("chat_model") or None) if chosen else None,
        has_key=bool(row["has_api_key"]),
    )


def read(path: Path) -> Legacy | None:
    """v0.3's settings, or None without a (readable) v0.3 database."""
    if not path.is_file():
        return None
    try:
        settings: dict[str, Any] = {
            r["key"]: _value(r["value"]) for r in _rows(path, "SELECT key, value FROM app_setting")
        }
        canvas: dict[str, Any] = settings.get("lms_canvas") or {}
        found = Legacy(
            caldav_username=settings.get("icloud_username") or None,
            split_spaces=settings.get("calendar_split_areas") is not False,
            push_tasks=settings.get("calendar_push_tasks") is not False,
            lms_url=canvas.get("url") or None,
            lms_user=canvas.get("user") or None,
            lms_account=canvas.get("account_id"),
        )
        sql = "SELECT id, name, kind, base_url, has_api_key FROM model_provider ORDER BY created_at"
        found.providers = [p for r in _rows(path, sql) if (p := _provider(r, settings))]
        sql = (
            "SELECT c.external_id AS href, c.uid, c.container, c.container_name, t.title,"
            " t.due_at, l.external_id AS lms_id FROM source_link c"
            " JOIN source_link l ON l.object_id = c.object_id AND l.source = 'learningx'"
            " AND l.object_type = 'task' LEFT JOIN task t ON t.id = c.object_id"
            " WHERE c.source = 'icloud' AND c.object_type = 'task'"
        )
        found.deadlines = [
            OldDeadline(
                href=r["href"],
                uid=r["uid"],
                calendar_url=r["container"],
                calendar=r["container_name"] or "",
                title=r["title"] or "",
                due_at=datetime.fromisoformat(r["due_at"]).replace(tzinfo=UTC)
                if r["due_at"]
                else None,
                lms_id=r["lms_id"],
            )
            for r in _rows(path, sql)
        ]
    except (sqlite3.Error, ValueError):
        return None
    return found
