"""Opt-in OS perception: the clipboard and the frontmost app's window, read on demand.

Every source is off until the user turns it on. What is read is redacted (keys, tokens,
passwords, personal numbers) and cut to a size cap before it is stored or shown, and
nothing is read while a password manager (or another denylisted app) is in front. The
recent captures live in runtime_state, outside event_log, so "지우기" really removes them.
They are local and sensitive: only a run on this Mac or my network may read them (the
os_context tool), never a cloud run or MCP."""

import asyncio
import re
from dataclasses import dataclass
from typing import Any, Protocol, cast
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from argos import connectors, services
from argos.i18n import t
from argos.models import (
    AgentRun,
    AgentRunStep,
    Approval,
    ArtifactState,
    ContextSummary,
    EventLog,
    Message,
    MessageThoughts,
    utcnow,
)
from argos.ws import Hub

SETTING = "perception"
RECENT = "perception:recent"
CLEARED_AT = "perception:cleared_at"
TOKEN_KEY = "perception.shortcut_token"
MAX_CHARS = 4000
MAX_RECENT = 20
DEFAULT_DENYLIST = [
    "com.1password.1password",
    "com.agilebits.onepassword7",
    "1Password",
    "com.apple.keychainaccess",
    "Keychain Access",
    "키체인 접근",
    "com.bitwarden.desktop",
    "Bitwarden",
    "com.apple.Passwords",
    "Passwords",
    "암호",
    "org.keepassxc.keepassxc",
    "KeePassXC",
    "LastPass",
    "Dashlane",
]


class PerceptionConfig(BaseModel):
    clipboard_enabled: bool = False
    active_window_enabled: bool = False
    shortcuts_enabled: bool = False
    denylist: list[str] = Field(default_factory=lambda: list(DEFAULT_DENYLIST), max_length=200)


@dataclass
class ActiveWindow:
    app: str
    bundle_id: str
    title: str


class OsPerceptionReader(Protocol):
    async def clipboard(self) -> str: ...

    async def active_window(self) -> ActiveWindow | None: ...


FRONT_SCRIPT = """
tell application "System Events"
  set p to first application process whose frontmost is true
  set n to name of p
  set b to bundle identifier of p
  set t to ""
  try
    set t to name of front window of p
  end try
end tell
return n & linefeed & b & linefeed & t
"""


class MacReader:
    """pbpaste and System Events through osascript (argv only, no shell, time-limited).
    Window titles need the Accessibility permission; without it the title is empty."""

    async def _run(self, *argv: str) -> str:
        proc = await asyncio.create_subprocess_exec(
            *argv, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
        )
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), 3)
        except TimeoutError:
            proc.kill()
            await proc.wait()
            return ""
        # Read past the cap only far enough to redact what crosses it.
        return out[: MAX_CHARS * 4].decode(errors="replace") if proc.returncode == 0 else ""

    async def clipboard(self) -> str:
        return await self._run("/usr/bin/pbpaste")

    async def active_window(self) -> ActiveWindow | None:
        out = await self._run("/usr/bin/osascript", "-e", FRONT_SCRIPT)
        parts = out.rstrip("\n").split("\n", 2)
        if len(parts) < 2 or not parts[0]:
            return None
        return ActiveWindow(parts[0], parts[1], parts[2] if len(parts) > 2 else "")


# Most specific first: a key inside a URL or a Bearer header is caught before the email or
# phone patterns see pieces of it.
_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "private_key",
        re.compile(
            r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)", re.S
        ),
    ),
    ("jwt", re.compile(r"\beyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]{8,}")),
    ("bearer", re.compile(r"(?i)\bbearer\s+[\w.~+/=-]{8,}")),
    ("api_key", re.compile(r"\bsk-(?:ant-|proj-)?[\w-]{16,}")),
    ("github_token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_\w{20,})")),
    ("slack_token", re.compile(r"\bxox[abprs]-[\w-]{10,}")),
    ("aws_key", re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b")),
    ("google_key", re.compile(r"\bAIza[\w-]{35}")),
    (
        "secret",
        re.compile(
            r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key|비밀번호|암호)"
            r"(\s*[:=]\s*)(\"[^\"]*\"|'[^']*'|[^\s&#]+)"
        ),
    ),
    ("rrn", re.compile(r"\b\d{6}-[1-4]\d{6}\b")),  # 주민등록번호
    (  # a US social security number; those never issued stay
        "ssn",
        re.compile(r"(?<![\d-])(?!000|666|9)\d{3}([ -])(?!00)\d{2}\1(?!0000)\d{4}(?![\d-])"),
    ),
    ("card", re.compile(r"\b(?:\d{4}[ -]?){3}\d{4}\b")),
    ("email", re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")),
    (  # Korean mobile, American (ten bare digits could be any number: separators or +1 only)
        "phone",
        re.compile(
            r"(?<![\d-])(?:\+82[ -]?|0)1[016-9][ -]?\d{3,4}[ -]?\d{4}(?![\d-])|"
            r"(?<![\d.-])(?:(?:\+?1[ .-]?)?(?:\([2-9]\d{2}\) ?|[2-9]\d{2}[ .-])[2-9]\d{2}[ .-]|"
            r"\+1[2-9]\d{2}[2-9]\d{2})\d{4}(?![\d-])"
        ),
    ),
]


def redact(text: str) -> tuple[str, list[str]]:
    """Masks secrets and personal numbers, then cuts to MAX_CHARS. Returns the kinds found."""
    found: list[str] = []
    for kind, pattern in _PATTERNS:

        def mask(m: re.Match[str], kind: str = kind) -> str:
            if kind == "secret":  # keep the label so the text still reads
                return f"{m.group(1)}{m.group(2)}[REDACTED]"
            return f"[REDACTED:{kind}]"

        text, n = pattern.subn(mask, text)
        if n:
            found.append(kind)
    if len(text) > MAX_CHARS:
        text = text[:MAX_CHARS] + "…"
    return text, found


# Query parameters whose values are credentials (matched on the whole name, any case).
_SECRET_PARAM = re.compile(
    r"(?i)^(?:.*(?:token|secret|password|passwd|pwd|api[_-]?key|apikey|auth|credential|"
    r"session|signature)|key|code|sig|sid|pass|state|otp)$"
)


def redact_url(url: str) -> tuple[str, list[str]]:
    """A URL from a Shortcut: no userinfo, credential-like query/fragment values masked,
    then the same text rules as everything else."""
    found: list[str] = []
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return redact(url)
    netloc = parts.netloc
    if "@" in netloc:
        netloc = netloc.rsplit("@", 1)[1]
        found.append("userinfo")

    def scrub(qs: str) -> str:
        pairs = parse_qsl(qs, keep_blank_values=True)
        if not any(value and _SECRET_PARAM.match(name) for name, value in pairs):
            return qs  # untouched, as written
        found.append("url_param")
        masked = [(n, "[REDACTED]" if v and _SECRET_PARAM.match(n) else v) for n, v in pairs]
        return urlencode(masked, safe="[]:/")

    text = urlunsplit((parts.scheme, netloc, parts.path, scrub(parts.query), scrub(parts.fragment)))
    text, kinds = redact(text)
    return text, found + kinds


def denied(window: ActiveWindow | None, denylist: list[str]) -> bool:
    if window is None:
        return False
    names = {d.strip().casefold() for d in denylist if d.strip()}
    return window.app.casefold() in names or window.bundle_id.casefold() in names


async def load_config(session: AsyncSession) -> PerceptionConfig:
    return PerceptionConfig.model_validate(await services.get_setting(session, SETTING, {}))


async def save_config(
    session: AsyncSession, hub: Hub, config: PerceptionConfig, actor: str
) -> None:
    await services.set_setting(session, hub, SETTING, config.model_dump(), actor)


async def recent(session: AsyncSession) -> list[dict[str, Any]]:
    return list(await connectors.get_state(session, RECENT, []))


def cleared_reply() -> str:
    return t(
        "[감지 맥락이 지워져 답을 비웠어요]",
        "[Answer removed because the recent context it used was cleared]",
    )


async def read_then_cleared(session: AsyncSession, decision: dict[str, Any] | None) -> bool:
    """True when the run first read OS context before the latest "지우기": whatever it
    writes from then on (its tool steps, its reply) may quote what was cleared."""
    read_at = (decision or {}).get("os_context_at")
    cleared_at = await connectors.get_state(session, CLEARED_AT)
    return isinstance(read_at, str) and isinstance(cleared_at, str) and cleared_at >= read_at


def scrub_step(kind: str, args: Any, result: Any) -> tuple[Any, Any]:
    """A tool step of a run whose OS context was cleared: nothing it said survives."""
    return None, (None if result is None and kind != "tool_result" else {"cleared": True})


async def clear_recent(session: AsyncSession, hub: Hub) -> list[str]:
    """Forgets the captures and everything derived from them in runs that read them: the
    reply body becomes `cleared_reply()` (in the message and its event_log entries alike), the
    tool steps after the first os_context call lose their inputs and outputs, as do the
    approvals they asked for, and states of artifacts drawn in those steps are deleted
    (event_log copies too). Returns the ids of those runs still going, for the caller to
    cancel (their pending approvals then expire); in the meantime they check CLEARED_AT
    before every tool call, step and reply. Written directly, not through services: an
    audited update would keep the old values in its own before_json."""
    cleared = cleared_reply()
    async with services.write_lock(session):
        await connectors.put_state(session, RECENT, [])
        await connectors.put_state(session, CLEARED_AT, utcnow().isoformat())
        readers = select(AgentRunStep.run_id).where(AgentRunStep.tool_name == "os_context")
        replies = list(
            await session.scalars(
                select(Message).where(
                    Message.run_id.in_(readers),
                    Message.role == "assistant",
                    Message.body != cleared,  # one in the other language: written again
                )
            )
        )
        ids = [m.id for m in replies]
        for message in replies:
            message.body = cleared
        await session.execute(delete(MessageThoughts).where(MessageThoughts.id.in_(ids)))
        await session.execute(  # they may have been summarised for later turns
            delete(ContextSummary).where(ContextSummary.space_id.in_({m.space_id for m in replies}))
        )
        first = aliased(AgentRunStep)
        first_read = (
            select(func.min(first.seq))
            .where(first.run_id == AgentRunStep.run_id, first.tool_name == "os_context")
            .scalar_subquery()
        )
        steps = list(
            await session.scalars(
                select(AgentRunStep).where(
                    AgentRunStep.run_id.in_(readers), AgentRunStep.seq > first_read
                )
            )
        )
        for step in steps:
            step.args_json, step.result_json = scrub_step(
                step.kind, step.args_json, step.result_json
            )
        states = list(
            await session.scalars(
                select(ArtifactState).where(ArtifactState.id.in_([s.id for s in steps]))
            )
        )
        for state in states:
            await session.delete(state)
        first_at = (
            select(func.min(first.created_at))
            .where(first.run_id == Approval.run_id, first.tool_name == "os_context")
            .scalar_subquery()
        )
        approvals = list(
            await session.scalars(
                select(Approval).where(
                    Approval.run_id.in_(readers), Approval.created_at >= first_at
                )
            )
        )
        for approval in approvals:
            approval.payload_json = {"cleared": True}
        active = list(
            await session.scalars(
                select(AgentRun.id).where(
                    AgentRun.id.in_(readers),
                    AgentRun.status.in_(("queued", "running", "waiting_approval", "repeating")),
                )
            )
        )
        entries = await session.scalars(
            select(EventLog).where(
                (EventLog.object_type == "message") & EventLog.object_id.in_(ids)
                | (EventLog.object_type == "artifact_state")
                & EventLog.object_id.in_([s.id for s in steps])
                | (EventLog.object_type == "approval")
                & EventLog.object_id.in_([a.id for a in approvals])
            )
        )
        for entry in entries:
            for attr in ("before_json", "after_json"):
                value = getattr(entry, attr)
                if not isinstance(value, dict):
                    continue
                if entry.object_type == "artifact_state":
                    setattr(entry, attr, {"cleared": True})
                elif entry.object_type == "approval" and "payload_json" in value:
                    setattr(
                        entry,
                        attr,
                        {**cast(dict[str, Any], value), "payload_json": {"cleared": True}},
                    )
                elif "body" in value:
                    setattr(entry, attr, {**cast(dict[str, Any], value), "body": cleared})
    # After the commit: screens refetch the emptied replies, steps and artifacts.
    events = (
        [("message", i) for i in ids]
        + [("artifact_state", s.id) for s in states]
        + [("approval", a.id) for a in approvals]
    )
    for object_type, object_id in events:
        hub.publish(
            {
                "type": "object.deleted" if object_type == "artifact_state" else "object.updated",
                "object_type": object_type,
                "object_id": object_id,
                "actor": "system",
                "data": {"body": cleared} if object_type == "message" else {},
            }
        )
    for run_id in {s.run_id for s in steps}:
        hub.publish(
            {
                "type": "object.updated",
                "object_type": "agent_run",
                "object_id": run_id,
                "actor": "system",
                "data": {},
            }
        )
    return active


async def capture(session: AsyncSession, reader: OsPerceptionReader) -> dict[str, Any]:
    """Reads the enabled sources once and keeps the redacted result among the recent ones.
    A denylisted app in front blocks the clipboard too (it may hold that app's secret)."""
    config = await load_config(session)
    if not (config.clipboard_enabled or config.active_window_enabled):
        raise services.ForbiddenError("OS perception is off", "perception_off")
    window = await reader.active_window()
    # Fail closed: an app we can't name (osascript failed, no bundle id) may be a password
    # manager, so nothing is read then either.
    unknown = window is None or not window.app.strip() or not window.bundle_id.strip()
    reason = "unknown_app" if unknown else "denylisted" if denied(window, config.denylist) else None
    item: dict[str, Any] = {
        "at": utcnow().isoformat(),
        "blocked": reason is not None,
        "reason": reason,
        "redacted": [],
    }
    if reason is not None:
        item["app"] = None  # not even which password manager was open
    elif window is not None:
        if config.active_window_enabled:
            title, kinds = redact(window.title)
            item |= {"app": window.app, "bundle_id": window.bundle_id, "title": title}
            item["redacted"] += kinds
        if config.clipboard_enabled:
            text, kinds = redact(await reader.clipboard())
            item["clipboard"] = text
            item["redacted"] += kinds
    async with services.write_lock(session):
        items = [item, *await recent(session)][:MAX_RECENT]
        await connectors.put_state(session, RECENT, items)
    return item
