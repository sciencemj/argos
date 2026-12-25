"""Canvas / LearningX LMS connector. The user pastes their school's LMS address and a
personal access token (Canvas: Account → Settings → New Access Token); the token lives in
the keychain. Only GET requests, only to that origin under `/api/v1/`, redirects never
followed. A sync lists the active courses (shown in Settings to map each to a space) and,
for every mapped course, brings its assignments in as tasks (title, due time, description;
the status stays the user's) and its recent announcements as notices in the space."""

from collections.abc import Callable
from datetime import timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from argos.connectors import (
    ConnectorError,
    JsonApi,
    SyncContext,
    html_text,
    https_origin,
    parse_time,
    post_once,
    string_map,
    upsert_task,
)
from argos.i18n import t
from argos.models import Space

KEY = "canvas"
NOTICE_DAYS = 30  # announcements older than this are not brought in

ClientFactory = Callable[[str, str], JsonApi]


def canvas_client(origin: str, token: str) -> JsonApi:
    return JsonApi(origin, "/api/v1/", {"Authorization": f"Bearer {token}"})


def _dicts(items: list[Any]) -> list[dict[str, Any]]:
    return [i for i in items if isinstance(i, dict)]  # pyright: ignore[reportUnknownVariableType]


class CanvasConnector:
    key = KEY
    default_interval = 15

    def __init__(self, client_factory: ClientFactory | None = None) -> None:
        self.client_factory: ClientFactory = client_factory or canvas_client

    @property
    def label(self) -> str:
        return t("학교 LMS (Canvas)", "School LMS (Canvas)")

    def validate(self, config: dict[str, Any]) -> dict[str, Any]:
        url = str(config.get("url") or "").strip()
        return {
            "url": https_origin(url) if url else "",
            "course_spaces": string_map(config.get("course_spaces") or {}),
        }

    def missing(self, config: dict[str, Any]) -> str | None:
        return None if config.get("url") else t("LMS 주소를 적어 주세요", "Enter the LMS address")

    async def sync(self, ctx: SyncContext) -> dict[str, int]:
        counts = {"courses": 0, "created": 0, "updated": 0, "notices": 0}
        client = self.client_factory(ctx.config["url"], ctx.secret)
        try:
            me = await client.get("/api/v1/users/self")
            if not isinstance(me, dict):
                raise ConnectorError(
                    t("LMS 계정 정보를 읽지 못했어요", "Couldn't read the LMS account")
                )
            ctx.found["account"] = str(me.get("name") or me.get("short_name") or "")  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
            courses = _dicts(
                await client.pages(
                    "/api/v1/courses", {"enrollment_state": "active", "per_page": "100"}
                )
            )
            listed = [
                {"id": str(c["id"]), "name": str(c.get("name") or c.get("course_code") or c["id"])}
                for c in courses
                if "id" in c and not c.get("access_restricted_by_date")
            ]
            ctx.found["courses"] = listed
            counts["courses"] = len(listed)
            mapping: dict[str, str] = ctx.config.get("course_spaces") or {}
            async with ctx.sessionmaker() as session:
                for course in listed:
                    space_id = mapping.get(course["id"])
                    if space_id is None or await session.get(Space, space_id) is None:
                        continue
                    await self._course(session, ctx, client, course, space_id, counts)
        finally:
            await client.aclose()
        ctx.note(
            t(
                f"과목 {counts['courses']} · 과제 새로 {counts['created']} · "
                f"바뀜 {counts['updated']} · 공지 {counts['notices']}",
                f"Courses: {counts['courses']} · new assignments: {counts['created']} · "
                f"updated: {counts['updated']} · announcements: {counts['notices']}",
            )
        )
        return counts

    async def _course(
        self,
        session: AsyncSession,
        ctx: SyncContext,
        client: JsonApi,
        course: dict[str, str],
        space_id: str,
        counts: dict[str, int],
    ) -> None:
        cid = course["id"]
        assignments = _dicts(
            await client.pages(f"/api/v1/courses/{cid}/assignments", {"per_page": "100"})
        )
        for item in assignments:
            if "id" not in item or item.get("workflow_state") == "deleted":
                continue
            notes = html_text(item.get("description"), 2000)
            if url := item.get("html_url"):
                notes = f"{notes}\n\n{url}".strip()
            outcome = await upsert_task(
                session,
                ctx.hub,
                source=KEY,
                external_id=f"assignment:{item['id']}",
                space_id=space_id,
                title=str(item.get("name") or t("과제", "Untitled assignment")),
                due_at=parse_time(item.get("due_at")),
                notes=notes or None,
                container=cid,
                container_name=course["name"],
                now=ctx.now,
            )
            if outcome in {"created", "updated"}:
                counts[outcome] += 1
        since = (ctx.now - timedelta(days=NOTICE_DAYS)).date().isoformat()
        notices = _dicts(
            await client.pages(
                "/api/v1/announcements",
                {"context_codes[]": f"course_{cid}", "start_date": since, "per_page": "50"},
            )
        )
        for item in notices:
            if "id" not in item:
                continue
            text = html_text(item.get("message"), 3000)
            tag = t(f"공지 · {course['name']}", f"Announcement · {course['name']}")
            body = f"[{tag}] {item.get('title') or ''}\n\n{text}"
            if url := item.get("html_url"):
                body = f"{body}\n\n{url}"
            posted = await post_once(
                session,
                ctx.hub,
                source=KEY,
                external_id=f"announcement:{item['id']}",
                space_id=space_id,
                body=body.strip(),
                container=cid,
                container_name=course["name"],
                now=ctx.now,
            )
            counts["notices"] += posted
