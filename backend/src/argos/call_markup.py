"""Finds raw tool-call markup in text, in any format the in-app models use (Hermes JSON,
Qwen <function=…>, Gemma 4, LFM's Python-like calls). Markup in code, a tag that is only
named and a call inside a sentence are text. The runtime asks for a found call again; a
saved answer that holds one is told as what happened instead (`plain_bodies`)."""

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, cast

from markdown_it import MarkdownIt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from argos.i18n import t
from argos.models import AgentRunStep, Message

CLOSER = {
    "<tool_call>": "</tool_call>",
    "<|tool_call>": "<tool_call|>",
    "<|tool_call_start|>": "<|tool_call_end|>",
    "<function=": "</function>",
}
_OPENER = re.compile("|".join(map(re.escape, CLOSER)))
_CLOSERS = re.compile(rf"\s*(?:{'|'.join(map(re.escape, CLOSER.values()))})")
# How a call begins after its wrapper, up to its first argument, and its tool's name.
# shortcut: a call with no tag at all (bare JSON or name(args)) is not recognized; match
# it by offered names if a model is seen writing that.
_HEAD = re.compile(
    r"\s*(?:<function=(?P<qwen>[\w.-]+)>\s*(?=<parameter=|</function>|\Z)"
    r"|\{(?=.*?\"name\"\s*:\s*\"(?P<json>[\w.-]+)\")"
    r"|call:(?P<gemma>[\w-]+)\s*\{"
    r"|\[\s*(?P<python>[\w.]+)\()",
    re.S,
)
# The same, cut off before its first argument (the end of a reply, or one still coming).
_BEGUN = re.compile(
    r"\s*(?:<(?:f(?:u(?:n(?:c(?:t(?:i(?:o(?:n(?:=(?P<qwen>[\w.-]*)(?:>\s*<?[a-z]*)?)?)?)?)?)?)?)?)?)?"
    r"|\{[^{}]*|c(?:a(?:l(?:l(?::(?P<gemma>[\w-]*))?)?)?)?|\[\s*(?P<python>[\w.]*))?"
)
_TOOL_NAME = re.compile(r'<function=([\w.-]+)|"name"\s*:\s*"([\w.-]+)"|call:([\w-]+)|\[([\w.]+)\(')
_MARKDOWN = MarkdownIt("commonmark")
_TICKS = re.compile(r"\\`|`+")
RESULT_CHARS = 300


def tool_named(body: str) -> str | None:
    m = _TOOL_NAME.search(body)
    return next((g for g in m.groups() if g), None) if m else None


def code_spans(text: str) -> list[tuple[int, int]]:
    """Where `text` is code as CommonMark reads it: fenced and indented blocks, `spans`."""
    lines = [0, *(m.end() for m in re.finditer(r"\r\n?|\n", text)), len(text)]
    found: list[tuple[int, int]] = []
    for token in _MARKDOWN.parse(text):
        if token.map is None or token.type not in ("fence", "code_block", "inline"):
            continue
        start, end = lines[token.map[0]], lines[min(token.map[1], len(lines) - 1)]
        if token.type != "inline":
            found.append((start, end))
            continue
        ticks = [m for m in _TICKS.finditer(text, start, end)]
        while ticks:  # a run of backticks closes with the next run of the same length
            m = ticks.pop(0)
            close = next(
                (i for i, t in enumerate(ticks) if t.group().lstrip("\\") == m.group()), None
            )
            if m.group()[0] == "`" and close is not None:
                found.append((m.start(), ticks[close].end()))
                del ticks[: close + 1]
    return found


@dataclass(frozen=True)
class Span:
    start: int
    end: int
    tool: str | None


def in_sentence(text: str, start: int, end: int, since: int = 0) -> bool:
    """Whether the call at start:end has words before and after it on its own line. Words
    on one side only are how models really call (LFM writes on right after its call).
    `since`: the end of the call before it."""
    before = text[max(since, text.rfind("\n", 0, start) + 1) : start]
    after = text[end:].partition("\n")[0]
    if m := _OPENER.search(after):  # the next call, not words
        after = after[: m.start()]
    after = re.sub(r"<[^<>]*>", "", after)  # leftover end tags
    return bool(re.search(r"[^\W\d_]", before) and re.search(r"[^\W\d_]", after))


def find(
    text: str,
    tools: Iterable[str],
    own: str | None = None,
    skip: Iterable[tuple[int, int]] = (),
    writing: bool = False,
) -> list[Span]:
    """The calls to one of `tools` in `text`, whole or cut off at its end. `own`: a start
    tag to leave alone (the caller reads it); `skip`: parts already read. `writing`: more is
    coming, so what may still become a call counts."""
    names, skip = set(tools), list(skip)
    found: list[Span] = []
    code: list[tuple[int, int]] | None = None
    at = base = 0
    while m := _OPENER.search(text, at):
        at = m.end()
        if any(a <= m.start() < b for a, b in skip):
            continue
        body = m.start() if m.group() == "<function=" else m.end()
        closer = CLOSER[m.group()]
        close = text.find(closer, body)
        tool = _tool(text[body : close if close >= 0 else len(text)], names, close < 0)
        if tool is None:
            continue
        end = len(text) if close < 0 else close + len(closer)
        while left := _CLOSERS.match(text, end):  # a wrapper's leftover end tags
            end = left.end()
        if code is None:  # from the end of the last call: its values open no code block
            code = [(a + base, b + base) for a, b in code_spans(text[base:])]
        inside = next((b for a, b in code if a <= m.start() < b), 0)
        if m.group() == own or inside:  # text, with all that is written in it
            at = max(at, inside, end if close >= 0 else 0)
            continue
        if close < 0 and not writing and not text[m.end() :].strip():
            if text[text.rfind("\n", 0, m.start()) + 1 : m.start()].strip():
                continue  # a tag named at the end of a sentence
        if close >= 0 and in_sentence(text, m.start(), end, base):
            at = end
            continue
        found.append(Span(m.start(), end, tool or None))
        at = base = end
        code = None
    return found


def _tool(body: str, names: set[str], is_open: bool) -> str | None:
    """The tool a call body calls; "" when it was cut off before saying; None: no call."""
    if m := _HEAD.match(body):
        name = next(g for g in m.groups() if g)
        # JSON may name something else first: any "name" that is a tool.
        said = {name, *re.findall(r'"name"\s*:\s*"([\w.-]+)"', body)} if m["json"] else {name}
        return next(iter(sorted(said & names)), None)
    if is_open and (m := _BEGUN.fullmatch(body)):
        name = next((g for g in m.groups() if g), "")
        if name in names:
            return name
        return "" if any(n.startswith(name) for n in names) else None
    return None


def shown_length(text: str, tools: Iterable[str], own: str) -> int:
    """How much of a reply still being written is surely not part of a call."""
    if calls := find(text, tools, own, writing=True):
        return calls[0].start
    tail = (k for t in CLOSER for k in range(1, len(t)) if text.endswith(t[:k]))
    return len(text) - max(tail, default=0)


def without_unfinished(text: str, tools: Iterable[str]) -> str:
    """An answer that was cut off anywhere, without the call it was then writing."""
    text = text.rstrip()
    calls = find(text, tools, writing=True)
    if calls and calls[-1].end == len(text):
        text = text[: calls[-1].start]
    tail = (k for t in CLOSER for k in range(1, len(t)) if text.endswith(t[:k]))
    return text[: len(text) - max(tail, default=0)].strip()


# Saved answers ---------------------------------------------------------------------------


def plain(text: str, steps: list[AgentRunStep], tools: Iterable[str], results: bool = True) -> str:
    """`text` with each raw call replaced by what the run's steps say happened to it.
    `results`: with the tool's result, cut short (the screen); else (the model) a call that
    ran is left out: `turn_record` tells of it, once and also when it failed."""
    ran: list[tuple[AgentRunStep, AgentRunStep]] = []  # (call, its result)
    asked: AgentRunStep | None = None
    for step in steps:
        if step.kind == "tool_call":
            asked = step
        elif step.kind == "tool_result" and asked is not None:
            ran.append((asked, step))
            asked = None
    names = {*tools, *(s.tool_name for s in steps if s.tool_name)}
    out, at = "", 0
    for span in find(text, names):
        raw = text[span.start : span.end]
        done = next(
            (r for r in ran if r[0].tool_name == span.tool and _same(r[0].args_json, raw)), None
        )
        name = f" {span.tool}" if span.tool else ""
        if done is None:
            note = t(
                f"(글로만 쓴 도구{name} 호출은 실행되지 않았어요)",
                f"(The{name} tool call was only written as text, so it didn't run)",
            )
        elif not results:
            note = ""
        else:
            result = json.dumps(done[1].result_json, ensure_ascii=False, default=str)
            # A result may itself quote markup (a web page): never let it back in.
            short = "…" if _OPENER.search(result) else result[:RESULT_CHARS]
            short += "…" if len(result) > RESULT_CHARS else ""
            note = t(f"(도구{name} 결과: {short})", f"(Result of the{name} tool: {short})")
        if done is not None:
            ran.remove(done)
        out += text[at : span.start] + note
        at = span.end
    out = (out + text[at:]).strip()
    return out or t("(도구를 썼어요)", "(Used a tool)")  # no provider takes an empty turn


def _same(args: Any, raw: str) -> bool:
    """Whether the arguments of a call that ran are the ones written in `raw`."""
    given = cast(dict[str, Any], args) if isinstance(args, dict) else {}
    return all(
        str(v) in raw or json.dumps(v, ensure_ascii=False)[1:-1] in raw
        for k, v in given.items()
        if k != "target" and isinstance(v, str | int | float) and not isinstance(v, bool)
    )


async def plain_bodies(
    session: AsyncSession, messages: Iterable[Message], tools: Iterable[str], results: bool = True
) -> dict[str, str]:
    """The bodies to use, by message id, of the answers that may hold raw calls. The rows
    stay as they are."""
    raw = [m for m in messages if m.role == "assistant" and _OPENER.search(m.body)]
    if not raw:
        return {}
    steps: dict[str | None, list[AgentRunStep]] = {}
    for step in await session.scalars(
        select(AgentRunStep)
        .where(AgentRunStep.run_id.in_({m.run_id for m in raw if m.run_id}))
        .order_by(AgentRunStep.run_id, AgentRunStep.seq)
    ):
        steps.setdefault(step.run_id, []).append(step)
    tools = set(tools)
    return {m.id: plain(m.body, steps.get(m.run_id, []), tools, results) for m in raw}
