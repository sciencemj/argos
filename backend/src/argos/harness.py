"""The native agent loop: stream a model turn, run the tools it asks for (behind the
permission gate), feed the results back, repeat until it answers without tools."""

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal, Protocol, cast

from pydantic import ValidationError

from argos import services
from argos.context_window import bound
from argos.runtime import LLM, Completion, Msg, TextDelta, ToolCall
from argos.tools import ToolContext, ToolDef, ToolKind, ToolRegistry

log = logging.getLogger(__name__)

PermissionMode = Literal["ask", "auto_edit", "full_auto"]
MAX_RESULT_CHARS = 20_000


def decide(kind: ToolKind, mode: PermissionMode) -> Literal["run", "ask"]:
    """Reads always run; writes run unless the mode is ask; deletes always ask."""
    if kind == "read":
        return "run"
    if kind == "write":
        return "ask" if mode == "ask" else "run"
    return "ask"


class ApprovalWaits:
    """Runs paused on a tool approval. The resolve API wakes a run at once; a DB re-check
    every `poll` seconds also catches a resolution this process did not see."""

    def __init__(self) -> None:
        self._futures: dict[str, asyncio.Future[str]] = {}

    def notify(self, approval_id: str, status: str) -> None:
        future = self._futures.get(approval_id)
        if future is not None and not future.done():
            future.set_result(status)

    async def wait(
        self,
        approval_id: str,
        check: Callable[[], Awaitable[str]],
        seconds: float,
        poll: float = 5.0,
    ) -> str:
        """The approval's final status: approved | denied | expired (timed out)."""
        loop = asyncio.get_running_loop()
        future = self._futures.setdefault(approval_id, loop.create_future())
        deadline = loop.time() + seconds
        try:
            while True:
                status = await check()
                if status != "pending":
                    return status
                remaining = deadline - loop.time()
                if remaining <= 0:
                    return "expired"
                try:
                    return await asyncio.wait_for(asyncio.shield(future), min(poll, remaining))
                except TimeoutError:
                    continue
        finally:
            self._futures.pop(approval_id, None)


class Hooks(Protocol):
    async def before_call(self) -> None: ...  # may raise to stop the loop (budget)

    async def usage(self, completion: Completion) -> None: ...  # after every model call

    async def token(self, text: str) -> None: ...

    async def step(
        self,
        kind: Literal["tool_call", "tool_result", "status"],
        tool_name: str | None,
        args: Any = None,
        result: Any = None,
        approval_id: str | None = None,
    ) -> None: ...

    async def approve(self, call: ToolCall, tool: ToolDef) -> bool: ...

    async def gate(
        self, call: ToolCall, tool: ToolDef, decision: Literal["run", "ask"]
    ) -> Literal["run", "ask", "refuse"]: ...  # may only tighten `decision`


@dataclass
class Result:
    text: str
    input_tokens: int = 0
    output_tokens: int = 0
    # Reported by the backend itself (CLI adapters); None: price from the table.
    cost_usd: float | None = None


async def run_tool(tool: ToolDef, call: ToolCall, ctx: ToolContext) -> Any:
    if call.error:
        return {"error": call.error}
    try:
        args = tool.params.model_validate(call.arguments)
    except ValidationError as exc:
        return {"error": "invalid arguments", "details": exc.errors(include_url=False)}
    try:
        return await tool.fn(ctx, args)
    except services.KernelError as exc:
        return {"error": str(exc), "code": exc.code}
    except Exception:
        log.exception("tool %s failed", tool.name)
        return {"error": "the tool failed"}


async def run_loop(
    llm: LLM,
    messages: list[Msg],
    registry: ToolRegistry,
    ctx: ToolContext,
    mode: PermissionMode,
    hooks: Hooks,
    max_steps: int = 50,
    prompt_tokens: int | None = None,
) -> Result:
    result = Result("")
    specs = registry.specs(cloud=ctx.cloud, vision=getattr(llm, "vision", True))
    for _ in range(max_steps):
        completion: Completion | None = None
        if prompt_tokens is not None:
            bound(messages, prompt_tokens)
        await hooks.before_call()
        async for event in llm.stream(messages, specs):
            if isinstance(event, TextDelta):
                if event.text:
                    await hooks.token(event.text)
            else:
                completion = event
        if completion is None:
            raise services.KernelError("the model returned nothing", "model_empty")
        await hooks.usage(completion)
        result.input_tokens += completion.input_tokens
        result.output_tokens += completion.output_tokens
        if completion.cost_usd is not None:
            result.cost_usd = (result.cost_usd or 0.0) + completion.cost_usd
        result.text = completion.text
        if not completion.tool_calls:
            return result
        messages.append(
            Msg("assistant", completion.text, completion.tool_calls, raw=completion.raw)
        )
        for call in completion.tool_calls:
            tool = registry.get(call.name)
            label: str | None = None
            if tool is not None and tool.confirm is not None:
                # Argos's word for what is being pressed, never the model's.
                call.arguments.pop("target", None)
                if label := await tool.confirm(ctx, call.arguments):
                    call.arguments["target"] = label
            await hooks.step("tool_call", call.name, call.arguments)
            if tool is None or (ctx.cloud and tool.local_only):
                output: Any = {"error": f"unknown tool {call.name}"}
            elif (
                gate := await hooks.gate(call, tool, "ask" if label else decide(tool.kind, mode))
            ) == "refuse":
                output = {
                    "error": "the OS context this run read was cleared: no more tool calls",
                    "code": "context_cleared",
                }
            elif gate == "ask" and not await hooks.approve(call, tool):
                output = {"error": "the user did not approve this action"}
            else:
                output = await run_tool(tool, call, ctx)
            # A picture goes to the model only: never into the stored step.
            image = (
                cast(dict[str, Any], output).pop("_image", None)
                if isinstance(output, dict)
                else None
            )
            await hooks.step("tool_result", call.name, result=output)
            content = json.dumps(output, ensure_ascii=False, default=str)[:MAX_RESULT_CHARS]
            images = [str(image)] if image else []
            messages.append(Msg("tool", content, tool_call_id=call.id, images=images))
    result.text = (result.text + "\n\n(도구 단계 한도에 도달해 멈췄습니다.)").strip()
    return result
