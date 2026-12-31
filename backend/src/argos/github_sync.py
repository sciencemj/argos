"""GitHub connector (read-only). A personal access token in the keychain; GET only, to the
API origin (api.github.com, or a GitHub Enterprise `/api/v3`), redirects never followed.
A sync brings into one chosen space: open issues and pull requests assigned to the user
and pull requests waiting for their review, as tasks (closed ones are marked done,
reopened ones go back to todo), and unread notifications as notices."""

from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import select

from argos import services
from argos.connectors import (
    ConnectorError,
    JsonApi,
    SyncContext,
    https_origin,
    link_for,
    post_once,
    upsert_task,
)
from argos.i18n import t
from argos.models import SourceLink, Space, Task

KEY = "github"
NOTIFICATIONS = 20  # newest unread notifications per sync

ClientFactory = Callable[[str, str], JsonApi]


def api_parts(url: str) -> tuple[str, str]:
    """(origin, path prefix) of the API: api.github.com at /, Enterprise at /api/v3/."""
    path = urlsplit(url).path.rstrip("/")
    return https_origin(url), (path + "/") if path else "/"


def github_client(api_url: str, token: str) -> JsonApi:
    origin, prefix = api_parts(api_url)
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    return JsonApi(origin, prefix, headers, max_pages=3)


def _dicts(items: Any) -> list[dict[str, Any]]:
    return [i for i in items if isinstance(i, dict)] if isinstance(items, list) else []  # pyright: ignore[reportUnknownVariableType]


def _repo(item: dict[str, Any]) -> str:
    repo = item.get("repository")
    if isinstance(repo, dict) and repo.get("full_name"):  # pyright: ignore[reportUnknownMemberType]
        return str(repo["full_name"])  # pyright: ignore[reportUnknownArgumentType]
    url = str(item.get("repository_url") or "")
    return "/".join(url.rstrip("/").split("/")[-2:])


class GitHubConnector:
    key = KEY
    label = "GitHub"
    default_interval = 15

    def __init__(self, client_factory: ClientFactory | None = None) -> None:
        self.client_factory: ClientFactory = client_factory or github_client

    def validate(self, config: dict[str, Any]) -> dict[str, Any]:
        url = str(config.get("api_url") or "https://api.github.com").strip().rstrip("/")
        origin, prefix = api_parts(url)  # raises on a non-https address
        return {
            "api_url": origin + prefix.rstrip("/"),
            "space_id": str(config.get("space_id") or ""),
            "issues": bool(config.get("issues", True)),
            "reviews": bool(config.get("reviews", True)),
            "notifications": bool(config.get("notifications", True)),
        }

    def missing(self, config: dict[str, Any]) -> str | None:
        return (
            None
            if config.get("space_id")
            else t("가져올 스페이스를 골라 주세요", "Choose a space to import into")
        )

    async def sync(self, ctx: SyncContext) -> dict[str, int]:
        counts = {"created": 0, "updated": 0, "closed": 0, "reopened": 0, "notices": 0}
        cfg = ctx.config
        client = self.client_factory(cfg.get("api_url") or "https://api.github.com", ctx.secret)
        prefix = client.prefix
        try:
            me = await client.get(f"{prefix}user")
            if not isinstance(me, dict) or not me.get("login"):  # pyright: ignore[reportUnknownMemberType]
                raise ConnectorError(
                    t("GitHub 계정 정보를 읽지 못했어요", "Couldn't read the GitHub account")
                )
            ctx.found["account"] = str(me["login"])  # pyright: ignore[reportUnknownArgumentType]
            async with ctx.sessionmaker() as session:
                space = await session.get(Space, cfg["space_id"])
                if space is None:
                    raise ConnectorError(
                        t(
                            "고른 스페이스가 없어졌어요. 다시 골라 주세요",
                            "The space you chose is gone. Choose another one.",
                        )
                    )
                open_ids: set[str] = set()
                items: list[tuple[str, dict[str, Any], str]] = []
                # Kinds listed in full: only those may close what is missing from them
                # (a page cap or a truncated search would close open work otherwise).
                complete: set[str] = set()
                if cfg.get("issues", True):
                    found = await client.pages(
                        f"{prefix}issues",
                        {"filter": "assigned", "state": "open", "per_page": "100"},
                    )
                    items += [(f"issue:{i['id']}", i, "") for i in _dicts(found) if "id" in i]
                    if found.complete:
                        complete.add("issue")
                if cfg.get("reviews", True):
                    query = "is:open is:pr review-requested:@me archived:false"
                    found = await client.get(
                        f"{prefix}search/issues", {"q": query, "per_page": "100"}
                    )
                    result: dict[str, Any] = found if isinstance(found, dict) else {}  # pyright: ignore[reportUnknownVariableType]
                    listed = _dicts(result.get("items"))
                    review = t("리뷰 요청 · ", "Review request · ")
                    items += [(f"review:{i['id']}", i, review) for i in listed if "id" in i]
                    total = result.get("total_count")
                    if (
                        result.get("incomplete_results") is False
                        and isinstance(total, int)
                        and total <= len(listed)
                    ):
                        complete.add("review")
                for external_id, item, label in items:
                    open_ids.add(external_id)
                    repo = _repo(item)
                    notes = f"{label}{repo}#{item.get('number', '')}\n{item.get('html_url', '')}"
                    outcome = await upsert_task(
                        session,
                        ctx.hub,
                        source=KEY,
                        external_id=external_id,
                        space_id=space.id,
                        title=str(item.get("title") or t("(제목 없음)", "(No title)")),
                        due_at=None,
                        notes=notes.strip(),
                        container=repo,
                        container_name=repo,
                        now=ctx.now,
                    )
                    if outcome in {"created", "updated"}:
                        counts[outcome] += 1
                    await self._reopen(session, ctx, external_id, counts)
                await self._close_missing(session, ctx, open_ids, complete, counts)
                if cfg.get("notifications", True):
                    found = await client.get(f"{prefix}notifications", {"per_page": "50"})
                    newest = sorted(
                        _dicts(found), key=lambda n: str(n.get("updated_at") or ""), reverse=True
                    )[:NOTIFICATIONS]
                    for note in newest:
                        subject: dict[str, Any] = note.get("subject") or {}
                        repo = _repo(note)
                        body = (
                            f"[GitHub · {repo}] {subject.get('title') or ''} "
                            f"({note.get('reason') or ''})"
                        )
                        counts["notices"] += await post_once(
                            session,
                            ctx.hub,
                            source=KEY,
                            external_id=f"notification:{note.get('id')}:{note.get('updated_at')}",
                            space_id=space.id,
                            body=body,
                            container=repo,
                            container_name=repo,
                            now=ctx.now,
                        )
        finally:
            await client.aclose()
        ctx.note(
            t(
                f"새로 {counts['created']} · 바뀜 {counts['updated']} · 닫힘 {counts['closed']} · "
                f"알림 {counts['notices']}",
                f"New: {counts['created']} · updated: {counts['updated']} · "
                f"closed: {counts['closed']} · notifications: {counts['notices']}",
            )
        )
        return counts

    async def _reopen(
        self, session: Any, ctx: SyncContext, external_id: str, counts: dict[str, int]
    ) -> None:
        link = await link_for(session, KEY, external_id)
        if link is None or link.etag != "closed":
            return
        async with services.write_lock(session):
            task = await session.get(Task, link.object_id, populate_existing=True)
            if task is not None and task.status == "done":
                await services.update(
                    session, ctx.hub, Task, task.id, {"status": "todo"}, f"connector:{KEY}"
                )
                counts["reopened"] += 1
            link.etag = None

    async def _close_missing(
        self,
        session: Any,
        ctx: SyncContext,
        open_ids: set[str],
        kinds: set[str],
        counts: dict[str, int],
    ) -> None:
        """Issues and pull requests no longer open (closed, merged, unassigned, reviewed)
        are marked done once; only of the kinds this sync listed."""
        rows = await session.scalars(
            select(SourceLink).where(SourceLink.source == KEY, SourceLink.object_type == "task")
        )
        for link in list(rows):
            kind = link.external_id.split(":", 1)[0]
            if kind not in kinds or link.external_id in open_ids or link.etag == "closed":
                continue
            async with services.write_lock(session):
                task = await session.get(Task, link.object_id, populate_existing=True)
                if task is not None and task.status != "done":
                    await services.update(
                        session, ctx.hub, Task, task.id, {"status": "done"}, f"connector:{KEY}"
                    )
                    counts["closed"] += 1
                link.etag = "closed"
