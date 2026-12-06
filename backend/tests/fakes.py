"""Fake models for runtime tests: scripted turns, no network."""

import asyncio
from collections.abc import AsyncIterator
from typing import Any

from argos.models import ModelProvider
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
