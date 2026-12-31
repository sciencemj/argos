"""External connectors: iCloud CalDAV, Canvas LMS, GitHub. Each is a module the user
switches on in Settings. Its settings (no secrets) live in `app_setting`
"connector:<key>" (written through services, so they are audited and undoable), its
secret (a token, an app password) in the keychain under "connector:<key>", and its status
(last sync, last error, counts, what it found) in `runtime_state`. Syncs run as
JobSupervisor jobs (kind "sync"): on the connector's interval, or now from Settings.
Objects a connector writes go through services with the actor "connector:<key>" and a
`source_link` row in the same transaction."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from argos import services
from argos.config import Settings
from argos.i18n import t
from argos.keychain import SecretStore
from argos.models import Message, RuntimeState, SourceLink, Space, Task, utcnow
from argos.supervisor import Job, JobSupervisor
from argos.ws import Hub

log = logging.getLogger(__name__)


class ConnectorError(Exception):
    """A message safe to show in Settings: never a token, a password or a signed URL."""


def actor(key: str) -> str:
    return f"connector:{key}"


def secret_key(key: str) -> str:
    return f"connector:{key}"


# Runtime state (not user data, not in event_log) ------------------------------------------


async def get_state(session: AsyncSession, key: str, default: Any = None) -> Any:
    row = await session.get(RuntimeState, key, populate_existing=True)
    return default if row is None else row.value_json


async def put_state(session: AsyncSession, key: str, value: Any) -> None:
    """Writes and commits one runtime_state row (under the write lock, so it never
    collides with a services write)."""
    async with services.write_lock(session):
        row = await session.get(RuntimeState, key, populate_existing=True)
        if row is None:
            session.add(RuntimeState(key=key, value_json=value))
        else:
            row.value_json = value
            row.updated_at = utcnow()


async def seed_cursor(session: AsyncSession, key: str) -> bool:
    """On the very first start, an event_log cursor begins at the newest entry (not the
    whole history). Called while the app starts, before it serves requests, so every
    entry a request writes afterwards is past it. True when it was just seeded."""
    from sqlalchemy import func, select

    from argos.models import EventLog

    async with services.write_lock(session):
        if await get_state(session, key) is not None:
            return False
        newest = await session.scalar(select(func.max(EventLog.seq)))
        await put_state(session, key, newest or 0)
        return True


async def personal_space(session: AsyncSession) -> str:
    """Where a connector puts what no mapping claims: the personal space (or the first)."""
    space = await session.scalar(select(Space).where(Space.kind == "personal"))
    space = space or await session.scalar(select(Space).order_by(Space.position))
    if space is None:
        raise ConnectorError(t("스페이스가 하나도 없어요", "There are no spaces"))
    return space.id


# The module interface -------------------------------------------------------------------


Notify = Callable[[str, str, str], Awaitable[Any]]


async def _no_notice(_title: str, _body: str, _path: str) -> None: ...


@dataclass
class SyncContext:
    sessionmaker: async_sessionmaker[AsyncSession]
    hub: Hub
    settings: Settings
    config: dict[str, Any]
    secret: str
    now: datetime
    note: Callable[[str], None] = lambda _line: None
    notify: Notify = _no_notice  # (title, body, path) to the user, as their settings allow
    # What the module reports besides counts (e.g. the courses it found), kept in status.
    found: dict[str, Any] = field(default_factory=dict[str, Any])


class Connector(Protocol):
    key: str
    default_interval: int  # minutes

    @property
    def label(self) -> str: ...

    def validate(self, config: dict[str, Any]) -> dict[str, Any]:
        """The settings to keep (normalised). Raises services.InvalidError."""
        ...

    def missing(self, config: dict[str, Any]) -> str | None:
        """Why it cannot sync yet with these settings (besides the secret), or None."""
        ...

    async def sync(self, ctx: SyncContext) -> dict[str, int]:
        """One sync; returns counts. Raises ConnectorError with a message to show."""
        ...


def config_key(key: str) -> str:
    return f"connector:{key}"


def status_key(key: str) -> str:
    return f"connector:{key}:status"


class Connectors:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        hub: Hub,
        supervisor: JobSupervisor,
        settings: Settings,
        secrets: SecretStore,
        modules: list[Connector],
    ) -> None:
        self.sessionmaker = sessionmaker
        self.hub = hub
        self.supervisor = supervisor
        self.settings = settings
        self.secrets = secrets
        self.modules = {m.key: m for m in modules}
        self.notify: Notify = _no_notice
        self._jobs: dict[str, Job] = {}
        self._lock = asyncio.Lock()  # one settings change or sync start at a time

    def module(self, key: str) -> Connector:
        found = self.modules.get(key)
        if found is None:
            raise services.NotFoundError(f"connector {key} not found", "connector_unknown")
        return found

    async def config(self, session: AsyncSession, key: str) -> dict[str, Any]:
        module = self.module(key)
        saved: dict[str, Any] = await services.get_setting(session, config_key(key)) or {}
        return {"enabled": False, "interval_minutes": module.default_interval, **saved}

    async def status(self, session: AsyncSession, key: str) -> dict[str, Any]:
        return await get_state(session, status_key(key)) or {}

    def running(self, key: str) -> bool:
        job = self._jobs.get(key)
        return job is not None and not job.task.done()

    @property
    def lock(self) -> asyncio.Lock:
        return self._lock

    async def save(
        self,
        session: AsyncSession,
        key: str,
        *,
        enabled: bool | None,
        interval_minutes: int | None,
        settings: dict[str, Any] | None,
        secret: str | None,
        actor_name: str,
    ) -> None:
        """Settings and secret. A new secret is kept before the settings that use it;
        an empty one deletes it (and switches the connector off)."""
        module = self.module(key)
        current = await self.config(session, key)
        merged = dict(current)
        if settings is not None:
            base = {k: v for k, v in current.items() if k not in {"enabled", "interval_minutes"}}
            merged = {**current, **module.validate({**base, **settings})}
        if interval_minutes is not None:
            if not 1 <= interval_minutes <= 24 * 60:
                raise services.InvalidError("interval out of range", "connector_interval")
            merged["interval_minutes"] = interval_minutes
        if secret is not None:
            if secret.strip():
                await self.secrets.set(secret_key(key), secret.strip())
            else:
                await self.secrets.delete(secret_key(key))
                merged["enabled"] = False
        if enabled is not None:
            merged["enabled"] = enabled
        if merged.get("enabled"):
            if not await self.secrets.get(secret_key(key)):
                raise services.InvalidError("the connector needs its secret", "connector_secret")
            if (reason := module.missing(merged)) is not None:
                raise services.InvalidError(reason, "connector_incomplete")
        if merged != current:
            await services.set_setting(session, self.hub, config_key(key), merged, actor_name)

    def sync_now(self, key: str) -> Job:
        module = self.module(key)
        if self.running(key):
            raise services.ConflictError("a sync is already running", "sync_running")
        name = t(f"{module.label} 동기화", f"{module.label} sync")
        job = self.supervisor.start(name, self._run(key), kind="sync", ref=key)
        self._jobs[key] = job
        return job

    async def _run(self, key: str) -> dict[str, Any]:
        module = self.module(key)
        job = self._jobs.get(key)
        async with self.sessionmaker() as session:
            config = await self.config(session, key)
            previous = await self.status(session, key)
        secret = await self.secrets.get(secret_key(key))
        started = utcnow()
        status: dict[str, Any] = {
            **previous,
            "state": "syncing",
            "last_attempt_at": started.isoformat(),
        }
        await self._put_status(key, status)
        ctx = SyncContext(
            self.sessionmaker,
            self.hub,
            self.settings,
            config,
            secret or "",
            started,
            note=(lambda line: self.supervisor.note(job, line)) if job else lambda _l: None,
            notify=self.notify,
        )
        try:
            if not secret:
                raise ConnectorError(
                    t("토큰이나 암호가 없어요", "The token or password is missing")
                )
            if (reason := module.missing(config)) is not None:
                raise ConnectorError(reason)
            counts = await module.sync(ctx)
        except asyncio.CancelledError:
            await asyncio.shield(self._put_status(key, {**status, "state": "idle"}))
            raise
        except ConnectorError as exc:
            status = {**status, **ctx.found, "state": "error", "last_error": str(exc)}
        except Exception as exc:  # a bug or an unexpected answer: no details (may hold data)
            log.exception("%s sync failed", key)
            kind = type(exc).__name__
            message = t(
                f"동기화 중 오류가 났어요 ({kind})", f"Something went wrong while syncing ({kind})"
            )
            status = {**status, **ctx.found, "state": "error", "last_error": message}
        else:
            status = {
                **status,
                **ctx.found,
                "state": "ok",
                "last_error": None,
                "last_sync_at": utcnow().isoformat(),
                "counts": counts,
            }
        await self._put_status(key, status)
        if status["state"] == "error":
            raise ConnectorError(status["last_error"])
        return status

    async def _put_status(self, key: str, value: dict[str, Any]) -> None:
        async with self.sessionmaker() as session:
            await put_state(session, status_key(key), value)
        self.hub.publish({"type": "connector.updated", "key": key})

    async def due(self, now: datetime) -> list[str]:
        """Enabled connectors whose last attempt is older than their interval."""
        found: list[str] = []
        async with self.sessionmaker() as session:
            for key in self.modules:
                config = await self.config(session, key)
                if not config.get("enabled") or self.running(key):
                    continue
                last = (await self.status(session, key)).get("last_attempt_at")
                interval = timedelta(minutes=float(config.get("interval_minutes") or 10))
                if last is None or datetime.fromisoformat(last) + interval <= now:
                    found.append(key)
        return found

    async def loop(self) -> None:
        """The timer: starts the connectors that are due."""
        while True:
            for key in await self.due(utcnow()):
                try:
                    self.sync_now(key)
                except (services.ConflictError, RuntimeError):
                    pass  # started meanwhile, or shutting down
            await asyncio.sleep(self.settings.connector_check_interval)

    async def recover(self) -> None:
        """A status left "syncing" by a stopped server is idle again."""
        async with self.sessionmaker() as session:
            for key in self.modules:
                status = await self.status(session, key)
                if status.get("state") == "syncing":
                    await put_state(session, status_key(key), {**status, "state": "idle"})


# A read-only JSON API client (Canvas, GitHub) ----------------------------------------------


def https_origin(value: str, code: str = "connector_url") -> str:
    """The https origin of what the user pasted ("lms.school.ac.kr/courses/1" too)."""
    from urllib.parse import urlsplit

    raw = value.strip()
    if "://" not in raw:
        raw = f"https://{raw}"
    try:
        url = urlsplit(raw)
        port = url.port
    except ValueError as exc:
        raise services.InvalidError("bad address", code) from exc
    if url.scheme != "https" or not url.hostname or url.username or url.password:
        raise services.InvalidError("an https address is needed", code)
    host = url.hostname if port in {None, 443} else f"{url.hostname}:{port}"
    return f"https://{host}"


class JsonApi:
    """GET only, to one origin under one path prefix, redirects never followed (the token
    must not travel), pages followed through `Link: rel="next"` only when they stay on
    that origin and prefix."""

    def __init__(
        self,
        origin: str,
        prefix: str,
        headers: dict[str, str],
        transport: Any = None,
        max_pages: int = 10,
    ) -> None:
        import httpx2

        self.origin = origin
        self.prefix = prefix
        self.max_pages = max_pages
        self._http = httpx2.AsyncClient(
            follow_redirects=False,
            timeout=30,
            transport=transport,
            headers={"User-Agent": "Argos", "Accept": "application/json", **headers},
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    def _check(self, url: str) -> None:
        """Same origin, under the prefix, and no path that a server could resolve
        elsewhere: no dot segments, empty segments or encoded slashes, even when
        percent-encoded (more than once)."""
        from urllib.parse import unquote, urlsplit

        parts = urlsplit(url)
        if f"{parts.scheme}://{parts.netloc}" != self.origin or not _safe_path(parts.path):
            raise ConnectorError(
                t(
                    "허용된 주소 밖으로는 요청하지 않아요",
                    "Argos sends no requests outside the allowed address",
                )
            )
        if not unquote(parts.path).startswith(self.prefix) or not parts.path.startswith(
            self.prefix
        ):
            raise ConnectorError(
                t(
                    "허용된 주소 밖으로는 요청하지 않아요",
                    "Argos sends no requests outside the allowed address",
                )
            )

    async def _get(self, url: str, params: dict[str, str] | None) -> Any:
        import httpx2

        self._check(url)
        try:
            request = self._http.build_request("GET", url, params=params)
            self._check(str(request.url))  # as it goes on the wire
            response = await self._http.send(request)
        except httpx2.HTTPError as exc:
            why = type(exc).__name__
            raise ConnectorError(
                t(f"서버에 연결하지 못했어요 ({why})", f"Couldn't connect to the server ({why})")
            ) from None
        if response.status_code in {401, 403}:
            raise ConnectorError(
                t("토큰이 맞지 않거나 권한이 없어요", "The token is wrong or lacks permission")
            )
        if 300 <= response.status_code < 400:
            raise ConnectorError(
                t(
                    "서버가 다른 주소로 보냈어요 (따라가지 않았어요)",
                    "The server redirected to another address (not followed)",
                )
            )
        if response.status_code >= 400:
            code = response.status_code
            raise ConnectorError(
                t(f"서버가 요청을 거절했어요 ({code})", f"The server refused the request ({code})")
            )
        try:
            return response.json(), response.links.get("next", {}).get("url")
        except ValueError:
            raise ConnectorError(
                t("서버가 JSON이 아닌 답을 보냈어요", "The server's answer isn't JSON")
            ) from None

    async def get(self, path: str, params: dict[str, str] | None = None) -> Any:
        body, _next = await self._get(self.origin + path, params)
        return body

    async def pages(self, path: str, params: dict[str, str] | None = None) -> "Listing":
        """Every page up to `max_pages`. `complete` is False when more pages were left:
        callers must not treat what is missing from a partial listing as gone."""
        found = Listing()
        url: str | None = self.origin + path
        for _ in range(self.max_pages):
            if url is None:
                break
            body, url = await self._get(url, params)
            params = None  # the next link carries them
            if not isinstance(body, list):
                raise ConnectorError(
                    t("서버가 목록이 아닌 답을 보냈어요", "The server's answer isn't a list")
                )
            found.extend(body)  # pyright: ignore[reportUnknownArgumentType]
        found.complete = url is None
        return found


class Listing(list[Any]):
    complete: bool = True


def _safe_path(path: str) -> bool:
    from urllib.parse import unquote

    if "\\" in path or "//" in path or not path.startswith("/"):
        return False
    decoded = path
    for _ in range(3):  # %252e%252e → %2e%2e → ..
        decoded, before = unquote(decoded), decoded
        if decoded == before:
            break
    else:
        return False  # still encoded after three passes: refuse rather than guess
    if "\\" in decoded or "//" in decoded or "%" in decoded:
        return False
    segments = decoded.split("/")[1:]
    return not any(s in {".", ".."} for s in segments)


def html_text(html: object, limit: int = 4000) -> str:
    """Visible text of an HTML body (scripts and styles dropped)."""
    from html.parser import HTMLParser

    class _Text(HTMLParser):
        def __init__(self) -> None:
            super().__init__(convert_charrefs=True)
            self.parts: list[str] = []
            self.skip = 0

        def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
            if tag in {"script", "style"}:
                self.skip += 1
            elif tag in {"br", "p", "li", "div", "tr"}:
                self.parts.append("\n")

        def handle_endtag(self, tag: str) -> None:
            if tag in {"script", "style"} and self.skip:
                self.skip -= 1

        def handle_data(self, data: str) -> None:
            if not self.skip:
                self.parts.append(data)

    parser = _Text()
    parser.feed("" if html is None else str(html))
    parser.close()
    lines = [" ".join(line.split()) for line in "".join(parser.parts).splitlines()]
    return "\n".join(line for line in lines if line)[:limit]


def string_map(value: object) -> dict[str, str]:
    """A {str: str} mapping from settings JSON (empty values dropped). Raises on others."""
    if not isinstance(value, dict):
        raise services.InvalidError("expected a mapping")
    items: dict[object, object] = value  # pyright: ignore[reportUnknownVariableType]
    return {str(k): str(v) for k, v in items.items() if v}


def parse_time(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else None


# Writing what a connector found -------------------------------------------------------------


async def link_for(session: AsyncSession, source: str, external_id: str) -> SourceLink | None:
    return await session.scalar(
        select(SourceLink)
        .where(SourceLink.source == source, SourceLink.external_id == external_id)
        .execution_options(populate_existing=True)
    )


# Argos's own words in what a connector brings in, and how they are hashed in either language:
# changing the app's language is no change outside, which would write over the user's edits.
OWN_WORDS = {
    "(No title)": "(제목 없음)",
    "Untitled assignment": "과제",
    "Review request · ": "리뷰 요청 · ",
}


def as_hashed(text: str) -> str:
    for en, ko in OWN_WORDS.items():
        if text.startswith(en):
            return ko + text.removeprefix(en)
    return text


def _digest(*values: object) -> str:
    import hashlib
    import json

    return hashlib.sha256(json.dumps(values, default=str).encode()).hexdigest()


async def upsert_task(
    session: AsyncSession,
    hub: Hub,
    *,
    source: str,
    external_id: str,
    space_id: str,
    title: str,
    due_at: datetime | None,
    notes: str | None,
    container: str,
    container_name: str,
    now: datetime,
) -> str:
    """One outside item as a task: "created", "updated" (its title, due time or notes
    changed outside), "same", or "gone" (the user deleted the task: not brought back).
    The task's status is the user's; the space is chosen once, at creation."""
    who = f"connector:{source}"
    due = due_at.isoformat() if due_at else None
    digest = _digest(as_hashed(title), due, notes and as_hashed(notes))
    link = await link_for(session, source, external_id)
    if link is None:
        async with services.write_lock(session):
            task = await services.create(
                session,
                hub,
                Task,
                {"space_id": space_id, "title": title[:500], "due_at": due_at, "notes": notes},
                who,
            )
            session.add(
                SourceLink(
                    object_type="task",
                    object_id=task.id,
                    source=source,
                    external_id=external_id,
                    container=container,
                    container_name=container_name,
                    content_hash=digest,
                    local_updated_at=task.updated_at,
                    last_synced_at=now,
                )
            )
        return "created"
    task = await session.get(Task, link.object_id, populate_existing=True)
    if task is None:
        return "gone"
    # Or as 0.4.6 hashed it: a title outside may start with one of our own English words.
    if link.content_hash in (digest, _digest(title, due, notes)):
        return "same"
    async with services.write_lock(session):
        changes = {"title": title[:500], "due_at": due_at, "notes": notes}
        task = await services.update(session, hub, Task, task.id, changes, who)
        link.content_hash = digest
        link.local_updated_at = task.updated_at
        link.last_synced_at = now
    return "updated"


async def post_once(
    session: AsyncSession,
    hub: Hub,
    *,
    source: str,
    external_id: str,
    space_id: str,
    body: str,
    container: str,
    container_name: str,
    now: datetime,
) -> bool:
    """An outside notice (announcement, notification) as a system message in the space,
    once: True when it was new."""
    if await link_for(session, source, external_id) is not None:
        return False
    async with services.write_lock(session):
        message = await services.create(
            session,
            hub,
            Message,
            {"space_id": space_id, "role": "system", "body": body[:8000]},
            f"connector:{source}",
        )
        session.add(
            SourceLink(
                object_type="message",
                object_id=message.id,
                source=source,
                external_id=external_id,
                container=container,
                container_name=container_name,
                last_synced_at=now,
            )
        )
    return True
