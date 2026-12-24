"""Finds raw tool-call markup in text, in any format the in-app engine knows (Hermes JSON,
Qwen <function=…>, Gemma 4, LFM's Python-like calls), and leaves alone what a code block or
`inline code` merely shows. The runtime asks for such a call again; a saved answer that
holds one is told as what happened instead (`plain_bodies`; the row is not rewritten)."""

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from argos.models import AgentRunStep, Message

CLOSER = {
    "<tool_call>": "</tool_call>",
    "<|tool_call>": "<tool_call|>",
    "<|tool_call_start|>": "<|tool_call_end|>",
    "<function=": "</function>",
}
# A wrapper counts once a call follows it (or while one still may, at the end of the text):
# prose that names the tag is only prose.
# shortcut: a call with none of these tags (bare JSON or name(args)) is not recognized;
# match offered tool names if a model is seen writing that.
_BEGINS = r"\s*(?:\Z|[{\[<]|call:|c\Z|ca\Z|cal\Z|call\Z)"
_OPEN = rf"(?:<tool_call>|<\|tool_call>|<\|tool_call_start\|>)(?={_BEGINS})|<function="
_CLOSERS = re.compile(rf"\s*(?:{'|'.join(map(re.escape, CLOSER.values()))})")
_CODE = re.compile(
    r"^[ \t]*(?P<fence>```+|~~~+)[^\n]*\n(?:.*?\n)??[ \t]*(?P=fence)[ \t]*$"
    r"|(?<!`)(?P<tick>`+)(?!`)[^\n]*?[^`\n](?P=tick)(?!`)",
    re.S | re.M,
)
_NAME = re.compile(r'<function=([\w.-]+)|"name"\s*:\s*"([\w.-]+)"|call:([\w-]+)|\[([\w.]+)\(')
RESULT_CHARS = 300


@dataclass(frozen=True)
class Span:
    start: int
    body: int  # where the text after the opening tag begins
    end: int
    tag: str
    closed: bool


def tool_named(body: str) -> str | None:
    m = _NAME.search(body)
    return next((g for g in m.groups() if g), None) if m else None


def spans(text: str, own: tuple[str, str] | None = None) -> list[Span]:
    """The calls in `text` outside code, in order; an unclosed one runs to the end. `own`:
    the model's (start, end) tags, which count whatever follows them, as does an `own` end
    tag with no start (tag = that end tag)."""
    closer = CLOSER | ({own[0]: own[1]} if own else {})
    pattern = re.compile("|".join([*map(re.escape, own or ()), _OPEN]))
    found: list[Span] = []
    at = 0
    while m := pattern.search(text, at):
        code = _CODE.search(text, at)
        if code and code.start() < m.start():
            at = code.end()
            continue
        tag = m.group()
        if own and tag == own[1]:
            found.append(Span(m.start(), m.end(), m.end(), tag, False))
            at = m.end()
            continue
        close = text.find(closer[tag], m.end())
        at = len(text) if close < 0 else close + len(closer[tag])
        found.append(Span(m.start(), m.end(), at, tag, close >= 0))
    return found


def safe_length(text: str, own: tuple[str, str]) -> int:
    """How much of a reply still being written may be shown: up to a call, or to what may
    be the start of one."""
    if found := spans(text, own):
        return found[0].start
    tail = (k for t in (*CLOSER, *own) for k in range(1, len(t)) if text.endswith(t[:k]))
    return len(text) - max(tail, default=0)


def plain(text: str, steps: Iterable[AgentRunStep], results: bool) -> str:
    """`text` with each raw call replaced by what the run's steps say happened to it.
    `results`: with the tool's result, cut short; else only whether it ran."""
    ran = [s for s in steps if s.kind == "tool_result"]
    out, at = "", 0
    for span in spans(text):
        if span.start < at:
            continue
        name = tool_named(text[span.start : span.end])
        step = next((s for s in ran if s.tool_name == name), None)
        label = f"도구 {name}" if name else "도구"
        if step is None:
            note = f"({label} 호출은 실행되지 않았어요)"
        else:
            ran.remove(step)
            note = f"({label} 호출이 처리됐어요)"
            if results:
                result = json.dumps(step.result_json, ensure_ascii=False, default=str)
                # A result may itself quote markup (a web page): never let it back in.
                short = "…" if spans(result) else result[:RESULT_CHARS]
                note = f"({label} 결과: {short}{'…' if len(result) > RESULT_CHARS else ''})"
        out += text[at : span.start] + note
        at = span.end
        while m := _CLOSERS.match(text, at):  # a wrapper's leftover end tags
            at = m.end()
    return out + text[at:]


async def plain_bodies(
    session: AsyncSession, messages: Iterable[Message], results: bool = True
) -> dict[str, str]:
    """The bodies to use, by message id, of the assistant messages that hold raw calls."""
    raw = [m for m in messages if m.role == "assistant" and spans(m.body)]
    if not raw:
        return {}
    steps: dict[str | None, list[Any]] = {}
    for step in await session.scalars(
        select(AgentRunStep)
        .where(AgentRunStep.run_id.in_({m.run_id for m in raw if m.run_id}))
        .order_by(AgentRunStep.seq)
    ):
        steps.setdefault(step.run_id, []).append(step)
    return {m.id: plain(m.body, steps.get(m.run_id, []), results) for m in raw}
