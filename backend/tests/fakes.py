"""Fake models for runtime tests: scripted turns, no network; fake embeddings and parser
for the knowledge engine."""

import asyncio
import hashlib
import re
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from argos.mlx_embed import EmbeddingModel
from argos.models import ModelProvider
from argos.parsers import Parsed, Section
from argos.perception import ActiveWindow
from argos.runtime import LLM, Completion, Event, Msg, TextDelta, ToolCall, ToolSpec


class FakeLLM:
    """Plays `turns` in order, one per model call; records what it was sent."""

    def __init__(self, *turns: Completion, delay: float = 0.0) -> None:
        self.turns = list(turns)
        self.calls: list[list[Msg]] = []
        self.tools: list[list[ToolSpec]] = []
        self.delay = delay

    async def stream(self, messages: list[Msg], tools: list[ToolSpec]) -> AsyncIterator[Event]:
        self.calls.append(list(messages))
        self.tools.append(tools)
        if self.delay:
            await asyncio.sleep(self.delay)
        turn = self.turns.pop(0)
        for word in turn.text.split(" "):
            if word:
                yield TextDelta(word + " ")
        yield turn


def answer(text: str, tokens: tuple[int, int] = (10, 5)) -> Completion:
    return Completion(text, input_tokens=tokens[0], output_tokens=tokens[1])


def call(name: str, args: dict[str, Any], call_id: str = "c1") -> Completion:
    return Completion("", [ToolCall(call_id, name, args)], input_tokens=10, output_tokens=5)


class Factory:
    """app.state.llm_factory: one LLM per model id (or `default`); logs every build."""

    def __init__(self, default: LLM | None = None, **by_model: LLM) -> None:
        self.default = default
        self.by_model = by_model
        self.built: list[tuple[str, str]] = []

    async def __call__(self, provider: ModelProvider, model_id: str) -> LLM:
        self.built.append((provider.id, model_id))
        llm = self.by_model.get(model_id.replace("-", "_").replace(".", "_"), self.default)
        assert llm is not None, f"no fake for {model_id}"
        return llm


class FakeEmbedder:
    """Deterministic bag-of-words vectors: texts sharing words are close (cosine)."""

    def __init__(self, model: str = "qwen3", dim: int = 64) -> None:
        self.model = model
        self.dim = dim
        self.calls: list[list[str]] = []
        self.queries: list[str] = []

    async def embed(self, texts: list[str], *, query: bool = False) -> list[list[float]]:
        self.calls.append(list(texts))
        if query:
            self.queries += texts
        out: list[list[float]] = []
        for text in texts:
            vector = [0.0] * self.dim
            for word in re.findall(r"\w+", text.lower()):
                vector[int(hashlib.md5(word.encode()).hexdigest(), 16) % self.dim] += 1.0
            out.append(vector)
        return out


class FakeMlxEmbedder(FakeEmbedder):
    """Stands in for mlx_embed.MlxEmbedder: the catalog model's name and dimension, no
    MLX and no download."""

    def __init__(self, model: EmbeddingModel, path: Path) -> None:
        super().__init__(f"mlx:{model.repo}", model.dim // 16)  # 64 or 24: small, distinct
        self.entry = model
        self.path = path


class EmbedderFactory:
    def __init__(self, embedder: FakeEmbedder | None = None) -> None:
        self.embedder = embedder or FakeEmbedder()
        self.built: list[tuple[str, str]] = []

    async def __call__(self, provider: Any, model: str) -> FakeEmbedder:
        self.built.append((provider.id, model))
        self.embedder.model = model
        return self.embedder


class FakeParser:
    """No real parsing: each line of the file is a section on its own page."""

    def parse(self, path: Path) -> Parsed:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        sections = [Section(line, page=i + 1) for i, line in enumerate(lines) if line.strip()]
        return Parsed("fake", sections, path.stem, len(lines))


class FakeOsPerceptionReader:
    """Stands in for pbpaste/osascript: tests set what the clipboard and front window hold."""

    def __init__(self, clipboard: str = "", window: ActiveWindow | None = None) -> None:
        self.text = clipboard
        self.window = window
        self.reads = 0

    async def clipboard(self) -> str:
        self.reads += 1
        return self.text

    async def active_window(self) -> ActiveWindow | None:
        return self.window


# How Qwen4's chat template reads its steps, as it stands at its head.
QWEN4_STEPS = """
{%- set enable_thinking = enable_thinking | default(none) -%}
{%- set reasoning_effort = reasoning_effort | default(none) -%}
{%- if reasoning_effort is not none and reasoning_effort not in ('xhigh', 'high', 'low', 'off') -%}
    {{- raise_exception('Unexpected reasoning effort ' ~ reasoning_effort ~ '.') -}}
{%- endif -%}
{%- if enable_thinking is none -%}
    {%- set effort = reasoning_effort if reasoning_effort is not none else 'high' -%}
{%- elif enable_thinking -%}
    {%- if reasoning_effort == 'off' -%}
        {{- raise_exception('Conflicting thinking settings.') -}}
    {%- endif -%}
    {%- set effort = reasoning_effort if reasoning_effort is not none else 'high' -%}
{%- else -%}
    {%- if reasoning_effort is not none and reasoning_effort != 'off' -%}
        {{- raise_exception('Conflicting thinking settings.') -}}
    {%- endif -%}
    {%- set effort = 'off' -%}
{%- endif -%}
{{- effort -}}
"""
