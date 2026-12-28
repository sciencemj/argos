"""How long a model thinks: the steps the composer may offer for each connection and model,
and the one it takes when nothing is chosen."""

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, get_args

from argos.models import ModelProvider
from argos.runtime import (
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


@dataclass(frozen=True)
class Steps:
    steps: list[Effort] = field(default_factory=list[Effort])
    default: Effort | None = None  # what no choice stands for, when that is known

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


class Efforts:
    def __init__(self, mlx: MlxLocalRuntime) -> None:
        self.mlx = mlx

    def of(self, provider: ModelProvider, model_id: str) -> Steps:
        if provider.kind == "mlx_local":
            folder = self.mlx.resolve(model_id)
            return template_steps(folder, self.mlx.thinks(folder))
        steps = list(KINDS.get(provider.kind, ()))
        if provider.kind == "strata":
            own: Any = (provider.config_json or {}).get("reasoning_effort")
            own = "off" if own == "none" else own
            return Steps(steps, own if own in steps else None)
        return Steps(steps)


def apply_effort(llm: object, effort: Effort | None) -> None:
    """For a chat turn: the composer's choice, already checked against its `Steps`; None: as
    configured, or for an in-app model its own default."""
    if isinstance(llm, MlxChatLLM):
        llm.thinking = llm.runtime.thinks(llm.model) if effort is None else effort != "off"
        llm.effort = effort if effort not in ("off", "on") else None
    elif effort is None:
        return
    elif isinstance(llm, OpenAIChatLLM):  # Strata
        llm.reasoning_effort = "none" if effort == "off" else effort
    elif isinstance(llm, ClaudeCodeAdapter | CodexAdapter):
        llm.effort = effort
