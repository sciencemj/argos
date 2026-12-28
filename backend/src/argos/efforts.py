"""How long a model thinks: the steps the composer may offer for each connection and model,
and the one it takes when nothing is chosen."""

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast, get_args
from urllib.parse import urlsplit

from argos.models import ModelProvider
from argos.providers import DEFAULT_URLS, LocalityProbe, ollama_root
from argos.runtime import (
    AnthropicLLM,
    ClaudeCodeAdapter,
    CodexAdapter,
    Effort,
    MlxChatLLM,
    MlxLocalRuntime,
    OpenAIChatLLM,
)

ORDER: tuple[Effort, ...] = get_args(Effort)

KINDS: dict[str, tuple[Effort, ...]] = {
    "strata": ("off", "low", "medium", "high"),  # off: reasoning_effort "none"
    "claude_code": ("low", "medium", "high", "xhigh", "max"),  # `claude --help`, 2.1
    # `codex exec --effort`: the docs (developers.openai.com/codex/config-reference) leave
    # the levels to the model; only the common three, not the newer xhigh/max/ultra.
    "codex": ("low", "medium", "high"),
}
# What a server is offered that says nothing of its models. One that refuses is asked again
# without (runtime.py), and then not offered them any more.
COMMON = "low medium high"


@dataclass(frozen=True)
class Steps:
    steps: list[Effort] = field(default_factory=list[Effort])
    default: Effort | None = None  # what no choice stands for, when that is known
    adaptive: bool = False  # Anthropic: `thinking` can be asked for beside the effort

    def take(self, effort: Effort) -> bool:
        """`on` is an older choice for a model that has named steps now: it thinks at its own."""
        return effort in self.steps or (effort == "on" and "off" in self.steps)


def template_steps(folder: str, thinks: bool) -> Steps:
    """What the installed chat template reads: the steps it names itself (Qwen4), else on and
    off (Qwen3.5, LFM, Gemma 4), else nothing. `thinks`: without a choice."""
    root = Path(folder)
    files = [root / "chat_template.jinja", root / "tokenizer_config.json"]
    text = "\n".join(f.read_text(errors="replace") for f in files if f.is_file())
    if "enable_thinking" not in text:
        return Steps()
    if named := re.search(r"reasoning_effort not in \(([^)]*)\)", text):
        names = re.findall(r"\w+", named[1])
        steps: list[Effort] = [e for e in ORDER if e in names]
        own = re.search(r"reasoning_effort is not none else \\?['\"](\w+)", text)
        default: Effort | None = next((e for e in steps if own and e == own[1]), None)
        if len(steps) > 1:
            return Steps(steps, default if thinks else "off")
    return Steps(["off", "on"], "on" if thinks else "off")


# Pattern of the whole model name -> its steps, then what it does without one ("": not known).
Table = list[tuple[str, str, str]]

# platform.claude.com/docs: build-with-claude/effort and adaptive-thinking, 2026-12-28. Only for
# a model whose capabilities the Models API did not say. "off" where thinking can be disabled;
# the default "off" where a request that says nothing does not think.
ALL = "low medium high xhigh max"
ANTHROPIC: Table = [
    (r"claude-(fable|mythos)-5(-\d)?", ALL, "high"),
    (r"claude-(opus-5-[56]|sonnet-5-6)", ALL, "medium"),
    (r"claude-sonnet-5-5", ALL, "high"),
    (r"claude-haiku-5-5", f"off {ALL}", "medium"),
    (r"claude-(opus|sonnet)-5", f"off {ALL}", "high"),
    (r"claude-opus-4-[78]", f"off {ALL}", "off"),
    (r"claude-(opus|sonnet)-4-6", "off low medium high max", "off"),
    (r"claude-opus-4-5", "off low medium high", "off"),
]
NOT_ADAPTIVE = re.compile(r"claude-opus-4-5")

# developers.openai.com/api/docs/models/<name>, 2026-12-28, for Chat Completions with tools,
# which every turn here is: "max" is not sure there, gpt-6-sol and -luna take tools only
# without thinking, gpt-6-astra and gpt-6.1-sol not at all.
OPENAI: Table = [
    (r"gpt-6\.3-astra", "low medium high xhigh", ""),
    (r"gpt-6\.2-(astra|sol)", COMMON, ""),
    (r"gpt-6-(sol|luna)", "off", "medium"),
    (r"gpt-(6-astra|6\.1-sol)", "", ""),
    (r"gpt-5\.6(-sol)?|gpt-5\.5", "off low medium high xhigh", "medium"),
    (r"gpt-5\.4(-mini)?|gpt-5\.2", "off low medium high xhigh", "off"),
    (r"gpt-5\.1", "off low medium high", "off"),
    (r"gpt-([5-9]|\d\d)[\w.-]*|o\d[\w.-]*", COMMON, ""),  # newer ones, not known here
]

# aistudio.google.com/docs: openai and thinking, 2026-12-28. "minimal" is not one of ours.
GEMINI: Table = [
    (r"gemini-4-carbon.*", COMMON, "medium"),
    (r"gemini-(4-neon|4-hydrogen|helium).*", "low medium high xhigh", "high"),
    (r"gemini-3\.[68]-flash", COMMON, "medium"),
    (r"gemini-3(\.1)?-(pro|flash)-preview.*", COMMON, "high"),
    (r"gemini-2\.5-flash-lite.*", "off low medium high", "off"),
    (r"gemini-2\.5-flash.*", "off low medium high", ""),
    (r"gemini-(1|2\.0).*", "", ""),
    (r"gemini-.*", COMMON, ""),
]


def _steps(names: str, default: str = "", adaptive: bool = False) -> Steps:
    steps: list[Effort] = [e for e in ORDER if e in names.split()]
    return Steps(steps, next((e for e in ORDER if e == default), None), adaptive)


def _listed(table: Table, model: str) -> Steps:
    name = re.sub(r"-(\d{8}|\d{4}-\d\d-\d\d|latest)$", "", model.removeprefix("models/"))
    row = next((r for r in table if re.fullmatch(r[0], name)), ("", "", ""))
    adaptive = table is ANTHROPIC and bool(row[1]) and not NOT_ADAPTIVE.fullmatch(name)
    return _steps(row[1], row[2], adaptive)


def anthropic_steps(model: str, capabilities: Any) -> Steps | None:
    """What the Models API says a model takes; None: it says nothing of it. What such a model
    does without a choice only its documentation says."""
    effort = getattr(capabilities, "effort", None)
    if effort is None:
        return None
    if not effort.supported:
        return Steps()
    names = [n for n in ALL.split() if getattr(getattr(effort, n, None), "supported", False)]
    types = getattr(getattr(capabilities, "thinking", None), "types", None)

    def can(name: str) -> bool:
        return bool(getattr(getattr(types, name, None), "supported", False))

    known = _listed(ANTHROPIC, model).default
    off = ["off"] if can("disabled") else []
    return _steps(" ".join([*off, *names]), known or "", can("adaptive"))


def ollama_steps(thinking: Any) -> Steps | None:
    """`thinking` of Ollama's /api/show: the values a model takes (false: without; true: it
    thinks, with no steps) and its default."""
    told = cast(dict[str, Any], thinking) if isinstance(thinking, dict) else {}
    values = told.get("values")
    if not isinstance(values, list):
        return None
    names: dict[Any, str] = {False: "off", True: "on", "none": "off"}
    taken = [names.get(v, str(v)) for v in cast(list[Any], values)]
    if set(taken) <= {"off"}:
        return Steps()
    own = told.get("default")
    return _steps(" ".join(taken), names.get(own, str(own)))


class Efforts:
    def __init__(self, mlx: MlxLocalRuntime, where: LocalityProbe | None = None) -> None:
        self.mlx = mlx
        self.where = where or LocalityProbe()
        # What a provider itself said of a model, and the models that refused a step: both for
        # as long as the app runs.
        self._told: dict[tuple[str, str, str], Steps] = {}
        self._refused: set[tuple[str, str, str]] = set()

    @staticmethod
    def _key(provider: ModelProvider, model_id: str) -> tuple[str, str, str]:
        url = provider.base_url or DEFAULT_URLS.get(provider.kind, "")
        return provider.kind, url.rstrip("/"), model_id

    def tell(self, provider: ModelProvider, model_id: str, steps: Steps) -> None:
        self._told[self._key(provider, model_id)] = steps

    def refuse(self, provider: ModelProvider, model_id: str) -> None:
        self._refused.add(self._key(provider, model_id))

    def of(self, provider: ModelProvider, model_id: str) -> Steps:
        if provider.kind == "mlx_local":
            folder = self.mlx.resolve(model_id)
            return template_steps(folder, self.mlx.thinks(folder))
        steps = list(KINDS.get(provider.kind, ()))
        if provider.kind == "strata":
            own: Any = (provider.config_json or {}).get("reasoning_effort")
            own = "off" if own == "none" else own
            known = Steps(steps, own if own in steps else None)
        elif steps:
            return Steps(steps)
        elif (key := self._key(provider, model_id)) in self._told:
            known = self._told[key]
        elif provider.kind == "anthropic":
            known = _listed(ANTHROPIC, model_id)
        elif provider.kind == "ollama":
            root = ollama_root(provider.base_url)
            known = ollama_steps(self.where.thinking.get((root, model_id))) or _steps(COMMON)
        else:
            host = urlsplit(key[1]).hostname
            tables = {
                "api.openai.com": OPENAI,
                "generativelanguage.googleapis.com": GEMINI,
            }
            table = tables.get(host or "")
            known = _listed(table, model_id) if table else _steps(COMMON)
        return Steps() if self._key(provider, model_id) in self._refused else known


def apply_effort(llm: object, effort: Effort | None, steps: Steps | None = None) -> None:
    """For a chat turn: the composer's choice, already checked against `steps`; None: as
    configured, or for an in-app model its own default."""
    if isinstance(llm, MlxChatLLM):
        llm.thinking = llm.runtime.thinks(llm.model) if effort is None else effort != "off"
        llm.effort = effort if effort not in ("off", "on") else None
    elif isinstance(llm, AnthropicLLM):
        llm.effort = effort
        llm.adaptive = bool(steps and steps.adaptive)
        llm.deep = (effort or (steps and steps.default)) in ("high", "xhigh", "max")
    elif effort is None:
        return
    elif isinstance(llm, OpenAIChatLLM):  # Strata, Ollama and the compatible servers too
        llm.reasoning_effort = {"off": "none", "on": "high"}.get(effort, effort)
    elif isinstance(llm, ClaudeCodeAdapter | CodexAdapter):
        llm.effort = effort
