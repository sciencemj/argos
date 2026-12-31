"""초안 나란히 검토: editable Markdown drafts with paragraph comments.

A draft is plain Markdown shown in the trusted host UI (never the sandboxed artifact
frame). Paragraphs are blocks split on blank lines, a fenced code block staying whole;
the screen splits the same way (`paragraphs` in `frontend/src/DraftPanel.tsx`). Every
saved change bumps `revision`, and every edit names the revision it was made on: a stale
one is refused (409 draft_conflict) instead of overwriting. A comment targets one paragraph of one
revision; a model may attach a proposed replacement, which only the user applies, and
only while that paragraph still starts with the quoted text."""

import re
from typing import Any, cast

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from argos import privacy, services
from argos.i18n import t
from argos.models import (
    AgentRun,
    AgentRunStep,
    Bot,
    Draft,
    DraftComment,
    Message,
    ModelProvider,
    Space,
)
from argos.providers import LocalityProbe
from argos.ws import Hub

QUOTE = 120
# How much of the draft a review request carries; the rest is named by its id.
HANDOFF_CHARS = 20_000
FENCE = re.compile(r"^\s*(```|~~~)")


def paragraphs(content: str) -> list[str]:
    blocks: list[str] = []
    current: list[str] = []
    fenced = False
    for line in content.replace("\r\n", "\n").split("\n"):
        if FENCE.match(line):
            fenced = not fenced
        if not fenced and not line.strip():
            if current:
                blocks.append("\n".join(current).strip("\n"))
                current = []
            continue
        current.append(line)
    if current:
        blocks.append("\n".join(current).strip("\n"))
    return [b for b in blocks if b.strip()]


def join(blocks: list[str]) -> str:
    return "\n\n".join(blocks)


def quote_of(block: str) -> str:
    return block.strip()[:QUOTE]


async def _draft(session: AsyncSession, draft_id: str) -> Draft:
    draft = await session.get(Draft, draft_id, populate_existing=True)
    if draft is None:
        raise services.NotFoundError(f"draft {draft_id} not found")
    return draft


def _current(draft: Draft, revision: int | None) -> None:
    if revision != draft.revision:
        raise services.ConflictError(f"the draft is at revision {draft.revision}", "draft_conflict")


async def create(
    session: AsyncSession, hub: Hub, data: dict[str, Any], actor: str
) -> tuple[Draft, bool]:
    """The draft, and whether it is new: opening the same reply or artifact again
    returns its draft."""
    space_id = data["space_id"]
    async with services.write_lock(session):
        if await session.get(Space, space_id) is None:
            raise services.NotFoundError(f"space {space_id} not found")
        source = came = None
        same = select(Draft).where(Draft.space_id == space_id).limit(1)
        if ref := data.get("source_message_id"):
            message = await session.get(Message, ref)
            if message is None or message.space_id != space_id:
                raise services.NotFoundError(f"message {ref} not found")
            source, same = message.body, same.where(Draft.source_message_id == ref)
            came = privacy.of(message)
        elif ref := data.get("source_step_id"):
            source, came = await _artifact_source(session, ref, space_id)
            same = same.where(Draft.source_step_id == ref)
        if source is not None:
            if (existing := await session.scalar(same)) is not None:
                return existing, False
            if not data.get("content"):
                data = {**data, "content": source}
            data = {**data, "sources": came}
        return await services.create(session, hub, Draft, data, actor), True


async def artifact_sources(session: AsyncSession, step_id: str | None) -> set[str]:
    """Where the words of an artifact came from: those of the run that drew it."""
    if step_id is None:
        return set()
    step = await session.get(AgentRunStep, step_id)
    run = step and await session.get(AgentRun, step.run_id)
    if step is None or run is None:
        raise services.NotFoundError(f"artifact {step_id} not found")
    return privacy.of(run)


async def _artifact_source(
    session: AsyncSession, step_id: str, space_id: str
) -> tuple[str, set[str]]:
    """The artifact's code as one fenced block (shown as text, never run here) and where
    the run that drew it had it from."""
    step = await session.get(AgentRunStep, step_id)
    run = step and await session.get(AgentRun, step.run_id)
    if (
        step is None
        or step.kind != "tool_call"
        or step.tool_name != "render_artifact"
        or run is None
        or run.space_id != space_id
    ):
        raise services.NotFoundError(f"artifact {step_id} not found")
    raw: Any = step.args_json
    if not isinstance(raw, dict):
        raise services.NotFoundError(f"artifact {step_id} was cleared")
    args = cast(dict[str, Any], raw)
    return f"```{args.get('kind', '')}\n{args.get('code', '')}\n```", privacy.of(run)


async def edit(
    session: AsyncSession,
    hub: Hub,
    draft_id: str,
    expected_revision: int,
    changes: dict[str, Any],
    actor: str,
) -> Draft:
    async with services.write_lock(session):
        draft = await _draft(session, draft_id)
        _current(draft, expected_revision)
        changes = {k: v for k, v in changes.items() if getattr(draft, k) != v}
        if not changes:
            return draft
        changes["revision"] = draft.revision + 1
        return await services.update(session, hub, Draft, draft_id, changes, actor)


async def comment(
    session: AsyncSession,
    hub: Hub,
    draft_id: str,
    revision: int,
    index: int,
    body: str,
    actor: str,
    proposed_text: str | None = None,
) -> tuple[Draft, DraftComment]:
    async with services.write_lock(session):
        draft = await _draft(session, draft_id)
        _current(draft, revision)
        blocks = paragraphs(draft.content)
        if not 0 <= index < len(blocks):
            raise services.InvalidError("no such paragraph", "draft_paragraph")
        data = {
            "draft_id": draft_id,
            "revision": revision,
            "paragraph_index": index,
            "quote": quote_of(blocks[index]),
            "body": body,
            "proposed_text": proposed_text,
            "sources": privacy.of(draft),  # the quote's
        }
        row = await services.create(session, hub, DraftComment, data, actor)
        return draft, row


async def _open_comment(session: AsyncSession, draft_id: str, comment_id: str) -> DraftComment:
    row = await session.get(DraftComment, comment_id, populate_existing=True)
    if row is None or row.draft_id != draft_id:
        raise services.NotFoundError(f"comment {comment_id} not found")
    if row.status != "open":
        raise services.ConflictError(f"the comment is {row.status}", "comment_closed")
    return row


async def propose(
    session: AsyncSession, hub: Hub, draft_id: str, comment_id: str, text: str, actor: str
) -> DraftComment:
    async with services.write_lock(session):
        await _open_comment(session, draft_id, comment_id)
        changes = {"proposed_text": text.strip()}
        return await services.update(session, hub, DraftComment, comment_id, changes, actor)


async def resolve(
    session: AsyncSession,
    hub: Hub,
    draft_id: str,
    comment_id: str,
    status: str,
    actor: str,
    expected_revision: int | None = None,
    text: str | None = None,
) -> tuple[Draft, DraftComment]:
    """applied: the paragraph becomes `text` or the proposal, on the revision the user
    saw and only if that paragraph still starts with the quote (else 409
    draft_conflict); the draft's revision goes up. dismissed: the draft is untouched."""
    async with services.write_lock(session):
        draft = await _draft(session, draft_id)
        row = await _open_comment(session, draft_id, comment_id)
        if status == "applied":
            _current(draft, expected_revision)
            new = (text or row.proposed_text or "").strip()
            if not new:
                raise services.InvalidError("nothing to apply", "draft_no_proposal")
            blocks = paragraphs(draft.content)
            index = row.paragraph_index
            if index >= len(blocks) or not blocks[index].strip().startswith(row.quote):
                raise services.ConflictError("the paragraph has changed", "draft_conflict")
            blocks[index] = new
            changes = {
                "content": join(blocks),
                "revision": draft.revision + 1,
                "sources": row.sources,
            }
            draft = await services.update(session, hub, Draft, draft_id, changes, actor)
        row = await services.update(
            session, hub, DraftComment, comment_id, {"status": status}, actor
        )
        return draft, row


async def detail(session: AsyncSession, draft_id: str) -> tuple[Draft, list[DraftComment]]:
    draft = await _draft(session, draft_id)
    rows = await session.scalars(
        select(DraftComment)
        .where(DraftComment.draft_id == draft_id)
        .order_by(DraftComment.created_at)
    )
    return draft, list(rows)


def revision_request(draft: Draft, row: DraftComment) -> str:
    """The chat message asking the space's agent for one paragraph's replacement."""
    return t(
        f"[초안 수정 요청] {draft.title} · 문단 {row.paragraph_index + 1}\n"
        f"> {row.quote}\n"
        f"요청: {row.body}\n"
        f"(draft_id {draft.id}, comment_id {row.id}: 이 문단만 고친 글을 "
        "propose_draft_edit로 제안해 주세요. 초안을 직접 바꾸지 마세요.)",
        f"[Draft edit request] {draft.title} · paragraph {row.paragraph_index + 1}\n"
        f"> {row.quote}\n"
        f"Request: {row.body}\n"
        f"(draft_id {draft.id}, comment_id {row.id}: rewrite only this paragraph and suggest it "
        "with propose_draft_edit. Do not change the draft directly.)",
    )


async def check_handoff(
    session: AsyncSession, space: Space, bot: Bot, where: LocalityProbe
) -> None:
    """Right before a review handoff: a bot pinned to a connection that is gone or off
    cannot answer (422 handoff_bot_unavailable), and a private space never goes to a bot
    pinned to a cloud model (403 handoff_private_cloud: pick a local bot). An unpinned
    bot is routed, and the router keeps a private space on local models."""
    if bot.provider_id is None:
        return
    provider = await session.get(ModelProvider, bot.provider_id)
    if provider is None or not provider.enabled:
        raise services.InvalidError(
            f"bot {bot.name}'s model connection is off", "handoff_bot_unavailable"
        )
    if space.private:
        await where.refresh([provider])
        if where(provider, bot.model or provider.model_id) == "cloud":
            raise services.ForbiddenError(
                "a private space is never reviewed by a cloud model", "handoff_private_cloud"
            )


def handoff_text(draft: Draft, bot: Bot, instruction: str) -> str:
    """The review request posted in the space: who reviews what, on which revision, and
    the paragraphs by index so the reviewer can answer with propose_draft_edit."""
    lines = [
        t(
            f"[검토 요청 → @{bot.name}] {draft.title} · {draft.revision}판",
            f"[Review request → @{bot.name}] {draft.title} · version {draft.revision}",
        ),
        t(f"요청: {instruction.strip()}", f"Request: {instruction.strip()}"),
        t(
            f"(draft_id {draft.id}: 고칠 문단은 propose_draft_edit에 draft_id와 "
            "paragraph_index를 넣어 제안해 주세요. 초안을 직접 바꾸지 마세요.)",
            f"(draft_id {draft.id}: suggest a change to a paragraph with propose_draft_edit, "
            "giving its draft_id and paragraph_index. Do not change the draft directly.)",
        ),
        "",
    ]
    used = 0
    for index, block in enumerate(paragraphs(draft.content)):
        if used + len(block) > HANDOFF_CHARS:
            lines.append(
                t(
                    f"(이하 생략: 초안 {draft.id}의 나머지 문단)",
                    f"(The remaining paragraphs of draft {draft.id} are left out.)",
                )
            )
            break
        lines.append(f"[paragraph_index {index}]\n{block}\n")
        used += len(block)
    return "\n".join(lines).rstrip()
