"""MCP server: the agents' domain tools (the native harness's own registry) for outside
agents such as Claude Code, Codex or Hermes, over Streamable HTTP at /mcp in the API
process. Writes go through services, so they land in event_log and reach open screens.

The caller names itself with `/mcp?agent=<name>` or `X-Argos-Agent: <name>`; its writes
are logged as `agent:<name>`. Outside agents count as cloud models: private spaces stay
hidden from them. A destructive tool never runs directly: it files an approval, and runs
(as that agent, under the same guards) once the user approves it in Argos."""

import inspect
import json
import re
from typing import Annotated, Any

from fastapi import FastAPI
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from argos import outgoing, privacy, services
from argos.i18n import t
from argos.knowledge import QueryEmbed
from argos.models import Approval, Event, Space, Task
from argos.tools import ToolContext, ToolDef, ToolRegistry, core_tools
from argos.ws import Hub

MCP_ACTION = "mcp_tool"
INSTRUCTIONS = """Argos is the user's personal AI OS and the single source of truth for
their spaces (courses, projects, areas), tasks, calendar events and memories. Record tasks,
deadlines and appointments here instead of keeping them yourself. Times need a timezone
offset (the user is usually in Asia/Seoul). Deleting waits for the user's approval."""
_AGENT = re.compile(r"^[a-z0-9_-]{1,40}$")
# What each destructive tool removes: checked before an approval is filed.
TARGETS: dict[str, type[Task] | type[Event]] = {"delete_task": Task, "delete_event": Event}


def caller(ctx: Context) -> str:
    request: Any = ctx.request_context.request
    raw = ""
    if request is not None:
        raw = request.query_params.get("agent") or request.headers.get("x-argos-agent") or ""
    raw = raw.strip().lower()
    return f"agent:{raw if _AGENT.match(raw) else 'mcp'}"


async def default_space(session: AsyncSession) -> str:
    """Where an item without a space goes: the personal space, else the first one."""
    space_id = await session.scalar(
        select(Space.id).order_by((Space.kind != "personal"), Space.position).limit(1)
    )
    if space_id is None:
        raise services.NotFoundError("no space yet")
    return space_id


async def _context(
    sessionmaker: async_sessionmaker[AsyncSession],
    hub: Hub,
    actor: str,
    embed_query: QueryEmbed | None = None,
) -> ToolContext:
    async with sessionmaker() as session:
        space_id = await default_space(session)
    return ToolContext(sessionmaker, hub, actor, space_id, cloud=True, embed_query=embed_query)


async def run_approved(
    approval: Approval,
    sessionmaker: async_sessionmaker[AsyncSession],
    hub: Hub,
    registry: ToolRegistry,
) -> None:
    payload = approval.payload_json
    tool = registry.get(str(payload.get("tool")))
    if tool is None or tool.kind != "destructive":
        raise services.InvalidError("unknown approved tool", "approval_tool")
    ctx = await _context(sessionmaker, hub, str(payload.get("actor") or "agent:mcp"))
    ctx.approval_id = approval.id  # the tool stamps it in the delete's transaction
    await tool.call(ctx, tool.params.model_validate(payload.get("args") or {}))


def _signature(tool: ToolDef) -> inspect.Signature:
    """The tool's argument model as keyword parameters (MCP reads the schema from them),
    after the MCP Context."""
    params = [inspect.Parameter("ctx", inspect.Parameter.KEYWORD_ONLY, annotation=Context)]
    for name, field in tool.fields.items():
        annotation = Annotated[
            field.annotation, *field.metadata, Field(description=field.description)
        ]
        default = inspect.Parameter.empty if field.is_required() else field.default
        params.append(
            inspect.Parameter(
                name, inspect.Parameter.KEYWORD_ONLY, default=default, annotation=annotation
            )
        )
    return inspect.Signature(params, return_annotation=Any)


def build_mcp(app: FastAPI) -> MCPServer:
    """Tools read app.state (sessionmaker, hub) when called."""
    mcp = MCPServer("argos", instructions=INSTRUCTIONS)
    registry = core_tools()
    missing = {t.name for t in registry.tools.values() if t.kind == "destructive"} - set(TARGETS)
    if missing:  # a new destructive tool must say what it removes, not run unchecked
        raise RuntimeError(f"destructive tools without an approval target: {missing}")

    async def ask(tool: ToolDef, ctx: ToolContext, args: Any) -> dict[str, Any]:
        target_id = str(args.id)
        async with ctx.sessionmaker() as session:
            item = await session.get(TARGETS[tool.name], target_id)
            if item is None:
                raise services.NotFoundError(f"{tool.name.removeprefix('delete_')} not found")
            sources = privacy.of(item)
            ctx.came(*sources)
            if await privacy.hidden(session, sources):
                raise services.ForbiddenError(
                    "a cloud model cannot read or change a private space", "private_space"
                )
            approval = await services.create(
                session,
                ctx.hub,
                Approval,
                {
                    "action": MCP_ACTION,
                    "payload_json": {
                        "tool": tool.name,
                        "kind": tool.kind,
                        "args": args.model_dump(mode="json"),
                        "actor": ctx.actor,
                        "title": item.title,
                    },
                    "sources": sources,
                },
                ctx.actor,
            )
        return {
            "approval_id": approval.id,
            "status": "pending",
            "message": t(
                "사용자 승인을 기다리는 중이에요. 승인 전에는 삭제되지 않아요.",
                "Waiting for the user's approval. Nothing is deleted until they approve.",
            ),
        }

    def register(tool: ToolDef) -> None:
        async def call(ctx: Context, **kwargs: Any) -> Any:
            try:
                # MCP fills in what was left out: an update would empty those fields.
                sent: dict[str, Any] = (ctx.request_context.params or {}).get("arguments") or {}
                given = {name: value for name, value in kwargs.items() if name in sent}
                args = tool.params.model_validate(given)
                tool_ctx = await _context(
                    app.state.sessionmaker,
                    app.state.hub,
                    caller(ctx),
                    app.state.knowledge.embed_query,
                )
                tool_ctx.timezone = app.state.settings.timezone
                if tool.kind == "destructive":
                    result = await ask(tool, tool_ctx, args)
                else:
                    result = await tool.call(tool_ctx, args)
                # An outside agent counts as a cloud model: its answer passes the same gate.
                await outgoing.allow(app.state.sessionmaker, tool_ctx.sources)
                # One JSON text block (MCP would split a list into one block per item).
                return json.dumps(result, ensure_ascii=False)
            except (services.KernelError, ValidationError) as exc:
                raise ToolError(str(exc)) from exc

        call.__name__ = call.__qualname__ = tool.name
        signature = _signature(tool)
        call.__signature__ = signature  # pyright: ignore[reportFunctionMemberAccess]
        call.__annotations__ = {n: p.annotation for n, p in signature.parameters.items()}
        call.__annotations__["return"] = Any
        mcp.add_tool(call, name=tool.name, description=tool.description, structured_output=False)

    for tool in registry.tools.values():
        if tool.mcp and not tool.local_only:  # OS context never leaves through MCP
            register(tool)
    return mcp
