"""The native agent loop: stream a model turn, run the tools it asks for (behind the
permission gate), feed the results back, repeat until it answers without tools."""

import asyncio
import hashlib
import json
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any, Literal, Protocol, cast
from urllib.parse import urlsplit

from pydantic import ValidationError
from sqlalchemy import select

from argos import services
from argos.context_window import NOTE, TooLongError, bound, size, spec_tokens
from argos.i18n import t
from argos.models import EventLog
from argos.privacy import SENSITIVE
from argos.runtime import (
    LLM,
    Completion,
    Msg,
    Rewind,
    RunState,
    State,
    TextDelta,
    ToolCall,
    closest_tool,
)
from argos.tools import (
    MISSING,
    ToolContext,
    ToolDef,
    ToolKind,
    ToolRegistry,
    front_page,
    web_address,
)

log = logging.getLogger(__name__)

PermissionMode = Literal["ask", "auto_edit", "full_auto"]
MAX_RESULT_CHARS = 20_000


def decide(kind: ToolKind, mode: PermissionMode) -> Literal["run", "ask"]:
    """Reads always run; writes run unless the mode is ask; deletes only run in full_auto
    (and there the run's hooks look again whether that still counts)."""
    if kind == "read":
        return "run"
    if kind == "write":
        return "ask" if mode == "ask" else "run"
    return "run" if mode == "full_auto" else "ask"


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

    # After every model call; `asked`: our estimate of the request's tokens.
    async def usage(self, completion: Completion, asked: int | None = None) -> None: ...

    async def token(self, text: str) -> None: ...

    async def rewind(self, count: int) -> None: ...  # the last `count` characters are gone

    async def state(self, name: RunState, tool: str | None = None) -> None: ...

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
    thoughts: str = ""  # behind the text (`Completion.thoughts`)
    input_tokens: int = 0
    output_tokens: int = 0
    # Reported by the backend itself (CLI adapters); None: price from the table.
    cost_usd: float | None = None


# Values that look like keys, besides what the router calls sensitive.
_SECRET = re.compile(r"\b(sk|pk|ghp|gho|xox[a-z]|AKIA|eyJ)[-_\w]{8,}|Bearer ", re.I)


def _received(value: Any, field: str, hidden: bool) -> str:
    text = json.dumps(value, ensure_ascii=False, default=str)
    if hidden or SENSITIVE.search(f"{field} {text}") or _SECRET.search(text):
        return f"received a value of type {type(value).__name__} (not repeated here)"
    return f"received {text[:80]}{'…' if len(text) > 80 else ''}"


def invalid_arguments(exc: ValidationError, tool: ToolDef, given: dict[str, Any]) -> list[str]:
    """One line for each wrong argument: what is wrong and, shortened, what was received."""
    fields = tool.params.model_fields
    problems: dict[str, tuple[list[str], str]] = {}
    for error in exc.errors(include_url=False):
        # `loc` also names the member of a union that was tried: only what is in `given`.
        path: list[str] = []
        value: Any = given
        for key in error["loc"]:
            if isinstance(value, dict) and key in value:
                value = cast(dict[Any, Any], value)[key]
            elif isinstance(value, list) and isinstance(key, int):
                value = cast(list[Any], value)[key]
            else:
                if error["type"] == "missing":
                    path.append(str(key))
                break
            path.append(str(key))
        name = ".".join(path) or "arguments"
        missing = error["type"] == "missing"
        field = fields.get(path[0]) if path else None
        hidden = not path or (field is not None and not field.repr)
        said = "" if missing else _received(value, name, hidden)
        reasons = problems.setdefault(name, ([], said))[0]
        reason = "required but not given" if missing else error["msg"]
        if reason not in reasons:
            reasons.append(reason)
    lines = [f"{n}: {', or '.join(r)}{f'; {v}' if v else ''}" for n, (r, v) in problems.items()]
    return lines


def unknown_arguments(tool: ToolDef, given: dict[str, Any]) -> list[str]:
    """What to say of arguments the tool does not take: left out silently, the model would
    think they worked. An empty one asks for nothing and is let through."""
    fields = tool.params.model_fields
    unknown = [k for k, v in given.items() if k not in fields and not _empty(v)]
    if not unknown or tool.params.model_config.get("extra") == "allow":
        return []
    # `target` is Argos's own on a tool that may ask first (`run_loop` fills it in).
    takes = [f for f in fields if not (tool.confirm and f == "target")]
    names = ", ".join(k[:40] for k in unknown[:5])
    lines = [f"not arguments of {tool.name}: {names} (it takes: {', '.join(takes) or 'none'})"]
    if "url" in unknown and tool.name.startswith("browser_"):
        lines.append(f"{tool.name} works on the page already open: open a url with browser_open")
    return lines


def _empty(value: Any) -> bool:
    return value in (None, [], {}) or (isinstance(value, str) and not value.strip())


def check_call(tool: ToolDef, call: ToolCall) -> dict[str, Any] | None:
    """Why this call cannot run, for the model to fix, or None."""
    if call.error:
        return {"error": call.error}
    details: list[str] = []
    try:
        tool.params.model_validate(call.arguments)
    except ValidationError as exc:
        details = invalid_arguments(exc, tool, call.arguments)
    details += unknown_arguments(tool, call.arguments)
    return {"error": "invalid arguments", "details": details} if details else None


async def run_tool(tool: ToolDef, call: ToolCall, ctx: ToolContext) -> Any:
    args = tool.params.model_validate(call.arguments)
    try:
        return await tool.call(ctx, args)
    except services.KernelError as exc:
        return {"error": str(exc), "code": exc.code}
    except Exception:
        log.exception("tool %s failed", tool.name)
        return {"error": "the tool failed"}


PUT_AWAY = (
    f"{NOTE}this picture is no longer shown. Go on with what you saw in it; look again only "
    "if the page has changed.]"
)


def repeated(name: str) -> str:
    return "\n\n" + t(
        f"(같은 도구 호출({name})을 결과 변화 없이 되풀이해 멈췄어요. 필요하면 다른 방법을 "
        "알려 주거나 다시 물어봐 주세요.)",
        f"(Stopped: the same tool call ({name}) kept giving the same result. If you still need "
        "this, suggest another way or ask again.)",
    )


def _host(url: Any) -> str:
    try:
        return urlsplit(web_address(str(url))).hostname or ""
    except ValueError:
        return ""


def _is_front(url: str) -> bool:
    return urlsplit(url).path in ("", "/") and not urlsplit(url).query


class Guesses:
    """Addresses that do not exist (400, 404 or 410), in a row and by host. After three the
    next one is refused, and the run goes on. The front page may always be opened, and any
    page of the host that opens starts the count again."""

    def __init__(self) -> None:
        self.missing: dict[str, int] = {}
        self.url = ""  # of the page now open

    def refuse(self, call: ToolCall) -> dict[str, Any] | None:
        url = web_address(str(call.arguments.get("url", "")))
        host = _host(url)
        if call.name != "browser_open" or self.missing.get(host, 0) < 3:
            return None
        if _is_front(url):
            return None
        return {
            "error": f"not opened: the last {self.missing[host]} addresses of {host} did not "
            f"exist. Open its front page ({front_page(url)}) and use its search box or links. "
            "If the user gave you this address, tell them, or try it again after the front page."
        }

    def note(self, call: ToolCall, output: Any) -> None:
        if not call.name.startswith("browser_") or not isinstance(output, dict):
            return
        result = cast(dict[str, Any], output)
        before, self.url = self.url, str(result.get("url") or self.url)
        url = web_address(str(call.arguments.get("url", "")))
        host = _host(url)
        if call.name == "browser_open":
            if result.get("status") in MISSING:
                self.missing[host] = self.missing.get(host, 0) + 1
            # A front page that refuses (403) is there, all the same.
            elif "error" not in result and ("status" not in result or _is_front(url)):
                self.missing.pop(host, None)
                self.missing.pop(_host(self.url), None)  # it may have led to another host
        # Reading the page of a missing address, or going back from it, opens nothing new.
        elif call.name in ("browser_click", "browser_type") and self.url != before:
            self.missing.pop(_host(self.url), None)


class Repeats:
    """Notices a run that keeps making calls it already made and gets nothing new. What
    counts is the outcome: reading a page again after an action changed it is new."""

    def __init__(self) -> None:
        self.seen: set[tuple[str, str]] = set()  # (call, outcome), the whole run
        self.count: dict[str, int] = {}  # times in a row a call had its latest outcome
        self.last: dict[str, str] = {}
        self.stalled = 0  # calls since one last brought anything new
        self.forgotten: dict[str, int] = {}

    def forget(self, calls: list[ToolCall]) -> None:
        """Results the model can no longer see (`context_window.bound`): getting one again is
        not a repeat. Three times a call, so that two results that do not fit together
        cannot go on for ever."""
        for key in map(self.key, calls):
            if self.forgotten.get(key, 0) < 3:
                self.forgotten[key] = self.forgotten.get(key, 0) + 1
                self.count.pop(key, None)
                self.last.pop(key, None)
                self.seen = {s for s in self.seen if s[0] != key}

    @staticmethod
    def key(call: ToolCall) -> str:
        given = {k: v for k, v in call.arguments.items() if k != "target"}  # Argos's label
        return f"{call.name} {json.dumps(given, sort_keys=True, default=str)}"

    def stop(self, call: ToolCall) -> bool:
        """Before a call: three failures or three equal results of it are enough, or five
        calls of any kind without anything new (a loop over several calls)."""
        key = self.key(call)
        times = self.count.get(key, 0)
        failed = self.last.get(key) == "error"
        return times >= 3 and (failed or self.stalled >= 2) or times >= 1 and self.stalled >= 5

    def note(self, call: ToolCall, output: Any, write: bool) -> str:
        """After a call: what to tell the model when it was a repeat."""
        key, outcome = self.key(call), _outcome(call, output)
        new = (key, outcome) not in self.seen
        self.seen.add((key, outcome))
        self.stalled = 0 if new else self.stalled + 1
        moved = write or call.name in ("browser_open", "browser_back")
        if new and moved and outcome != "error":  # something changed: others may be retried
            self.count.clear()
            self.last.clear()
        self.count[key] = self.count.get(key, 0) + 1 if self.last.get(key) == outcome else 1
        self.last[key] = outcome
        if (times := self.count[key]) < 2:
            return ""
        if outcome == "error":
            said = f"failed {times} times. Unless something changed since, it will fail again"
        else:
            said = f"brought nothing new {times} times. Use what you already have"
        return (
            f"{NOTE}this exact call has now {said}: do something different, or tell the "
            "user. The run is stopped if you keep repeating it.]"
        )


class Finished:
    """The writes a run completed. The same one is not run again in that run, whether or not
    the model still sees its result: it would leave a second item. The user's next message
    is a new run, so a second one asked for then is made. One whose result is no longer
    there (undone or deleted since) may be made again."""

    def __init__(self) -> None:
        self.done: dict[str, tuple[str, Any, int]] = {}  # slot -> (arguments, result, entry)

    @staticmethod
    def _key(call: ToolCall, tool: ToolDef, ctx: ToolContext) -> tuple[str, str]:
        """The arguments as the tool uses them, however they were written. For an update
        the slot is its item: setting it back after another change is no repeat."""
        given = tool.params.model_validate(call.arguments)
        if tool.name.startswith("update_"):
            used = given.model_dump(exclude_unset=True)
        else:
            used = tool.settle(ctx, given) if tool.settle else given.model_dump()
            used = {k: v for k, v in used.items() if v is not None}
        args = json.dumps(used, sort_keys=True, default=_plain)
        item = call.arguments.get("task_id") or call.arguments.get("event_id")
        return f"{tool.name} {item if tool.name.startswith('update_') else args}", args

    async def find(self, call: ToolCall, tool: ToolDef, ctx: ToolContext) -> dict[str, Any] | None:
        if not tool.once:
            return None
        slot, args = self._key(call, tool, ctx)
        before = self.done.get(slot)
        if before is None or before[0] != args or not await self._stands(tool, ctx, *before[1:]):
            return None
        return {
            "already_done": "This exact call already ran in this turn, so it was not run "
            "again. Go on with the result below. A second identical one is made only when "
            "the user asks for it in a new message.",
            "result": before[1],
        }

    async def add(self, call: ToolCall, tool: ToolDef, ctx: ToolContext, output: Any) -> None:
        if not tool.once or (isinstance(output, dict) and "error" in output):
            return
        slot, args = self._key(call, tool, ctx)
        entry = await self._last_entry(ctx, output)
        self.done[slot] = (args, output, entry.seq if entry else 0)

    @staticmethod
    async def _last_entry(ctx: ToolContext, output: Any) -> EventLog | None:
        """The latest logged change of the item a result is about."""
        if not isinstance(output, dict):
            return None
        result = cast(dict[str, Any], output)
        names = ("id", "deleted", "approval_id", "comment_id")
        item = next((result[n] for n in names if result.get(n)), None)
        if item is None:
            return None
        query = select(EventLog).where(EventLog.object_id == str(item))
        async with ctx.sessionmaker() as session:
            return await session.scalar(query.order_by(EventLog.seq.desc()).limit(1))

    async def _stands(self, tool: ToolDef, ctx: ToolContext, output: Any, seq: int) -> bool:
        """Whether what the call did is still so."""
        last = await self._last_entry(ctx, output)
        if last is None:
            return True
        # A memory the user stopped using stays as a row.
        retracted = (last.after_json or {}).get("status") == "retracted"
        gone = last.kind == "object.deleted" or retracted
        if tool.kind == "destructive":
            return gone
        if gone:
            return False
        if not tool.name.startswith("update_"):
            return True
        async with ctx.sessionmaker() as session:
            ours = await session.get(EventLog, seq)
        return ours is None or ours.undone_at is None


def _plain(value: Any) -> str:
    """One text for one moment, whatever offset it was given with."""
    return str(value.astimezone(UTC) if isinstance(value, datetime) else value)


def _outcome(call: ToolCall, output: Any) -> str:
    """What a call brought, without what differs each time although nothing did."""
    if isinstance(output, dict) and "error" in output:
        return "error"
    if call.name == "browser_open":  # a live page never reads the same twice
        return "opened"
    # A second, equal item or picture.
    volatile = ("id", "position", "created_at", "updated_at", "taken_at")
    if isinstance(output, dict):
        output = {k: v for k, v in cast(dict[str, Any], output).items() if k not in volatile}
    text = json.dumps(output, sort_keys=True, default=str)
    return hashlib.sha256(text.encode()).hexdigest()


def put_away(messages: list[Msg]) -> None:
    """Takes the screenshots out of the prompt. A line says so after each result, whose text
    stays as it is: a model that keeps what it read reads only what follows."""
    for i, m in enumerate(messages):
        if m.images:
            messages[i] = replace(m, images=[], content=m.content + PUT_AWAY)


def _said(kept: list[Completion], new: Completion) -> list[Completion]:
    """What the answer is made of, once `new` is in it. A model may write its answer again in
    the next step: said twice, it is in there once."""

    def words(step: Completion) -> str:
        return " ".join(step.text.split())

    if any(words(new) in words(k) for k in kept):  # also when it says nothing
        return kept
    return [*(k for k in kept if words(k) not in words(new)), new]


async def run_loop(
    llm: LLM,
    messages: list[Msg],
    registry: ToolRegistry,
    ctx: ToolContext,
    mode: PermissionMode,
    hooks: Hooks,
    max_steps: int = 50,
    prompt_tokens: int | None = None,
    window: int | None = None,
) -> Result:
    result = Result("")
    specs = registry.specs(cloud=ctx.cloud, vision=getattr(llm, "vision", True))
    ctx.sees = any(s.name == "browser_screenshot" for s in specs)
    looks_once = bool(getattr(llm, "looks_once", False))
    repeats, finished, guesses = Repeats(), Finished(), Guesses()
    kept: list[Completion] = []
    for _ in range(max_steps):
        completion: Completion | None = None
        if prompt_tokens is not None:
            reads = {name for name, t in registry.tools.items() if not t.once}
            repeats.forget(bound(messages, prompt_tokens, reads))
        if window is not None and spec_tokens(specs) + sum(map(size, messages)) > window:
            raise TooLongError()  # a server would drop the start of it without a word
        await hooks.before_call()
        await hooks.state("preparing")
        async for event in llm.stream(messages, specs):
            if isinstance(event, State):
                await hooks.state(event.name, event.tool)
            elif isinstance(event, TextDelta):
                if event.text.strip():
                    await hooks.state("writing")
                if event.text:
                    await hooks.token(event.text)
            elif isinstance(event, Rewind):
                await hooks.rewind(event.count)
            else:
                completion = event
        if completion is None:
            raise services.KernelError("the model returned nothing", "model_empty")
        await hooks.usage(completion, spec_tokens(specs) + sum(map(size, messages)))
        result.input_tokens += completion.input_tokens
        result.output_tokens += completion.output_tokens
        if completion.cost_usd is not None:
            result.cost_usd = (result.cost_usd or 0.0) + completion.cost_usd
        said = _said(kept, completion)
        result.text = "\n\n".join(s.text.strip() for s in said) if said[1:] else said[0].text
        if not completion.tool_calls:
            if completion.cut and not result.text.strip():
                raise services.KernelError(
                    "no_room_to_answer: the length was used up before the answer",
                    "no_room_to_answer",
                )
            result.thoughts = "\n\n".join(s.thoughts for s in said if s.thoughts)
            return result
        # What is written beside a lookup is a note on the way to the answer. But nothing is
        # looked up by saving a memory: what stands beside that is the answer.
        if all(call.name == "remember" for call in completion.tool_calls):
            kept = said
        if looks_once:
            put_away(messages)
        told = frozenset(ctx.sources)  # it may quote anything it was sent
        messages.append(
            Msg(
                "assistant",
                completion.text,
                completion.tool_calls,
                raw=completion.raw,
                thoughts=completion.thoughts,
                sources=told,
            )
        )
        for call in completion.tool_calls:
            if repeats.stop(call):
                result.text = (result.text + repeated(call.name[:60])).strip()
                return result
            tool = registry.get(call.name)
            label: str | None = None
            wrote = False
            if tool is not None and tool.confirm is not None:
                # Argos's word for what is being pressed, never the model's.
                call.arguments.pop("target", None)
                if label := await tool.confirm(ctx, call.arguments):
                    call.arguments["target"] = label
            await hooks.step("tool_call", call.name, call.arguments)
            if tool is None or (ctx.cloud and tool.local_only):
                close = closest_tool(call.name, [s.name for s in specs])
                hint = f": did you mean {close}?" if close else ""
                output: Any = {"error": f"unknown tool {call.name[:60]}{hint}"}
            elif (
                gate := await hooks.gate(call, tool, "ask" if label else decide(tool.kind, mode))
            ) == "refuse":
                output = {
                    "error": "the OS context this run read was cleared: no more tool calls",
                    "code": "context_cleared",
                }
            elif (wrong := check_call(tool, call)) is not None:
                output = wrong  # before asking the user to approve what cannot run
            elif (refused := guesses.refuse(call)) is not None:
                output = refused
            elif (before := await finished.find(call, tool, ctx)) is not None:
                output = before
            elif gate == "ask" and not await hooks.approve(call, tool):
                output = {"error": "the user did not approve this action"}
            else:
                await hooks.state("tool", tool.name)
                output = await run_tool(tool, call, ctx)
                await finished.add(call, tool, ctx, output)
                guesses.note(call, output)
                wrote = tool.kind != "read"
            # A picture goes to the model only: never into the stored step.
            image = (
                cast(dict[str, Any], output).pop("_image", None)
                if isinstance(output, dict)
                else None
            )
            await hooks.step("tool_result", call.name, result=output)
            content = json.dumps(output, ensure_ascii=False, default=str)[:MAX_RESULT_CHARS]
            content += repeats.note(call, output, wrote)
            images = [str(image)] if image else []
            if images and looks_once:  # two in one step: only the newer one
                put_away(messages)
            told = frozenset(ctx.sources)
            messages.append(Msg("tool", content, tool_call_id=call.id, images=images, sources=told))
    limit = t(
        "(도구 단계 한도에 도달해 멈췄습니다.)", "(Stopped: this answer used all its tool steps.)"
    )
    result.text = f"{result.text}\n\n{limit}".strip()
    return result
