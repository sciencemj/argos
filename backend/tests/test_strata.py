"""Strata (a local OpenAI-compatible engine): what its connection sends. Its model list is
in test_model_list.py."""

import asyncio
from typing import Any

from argos.keychain import MemoryStore
from argos.models import ModelProvider
from argos.providers import make_llm_factory
from argos.runtime import MlxLocalRuntime, OpenAIChatLLM


def test_a_strata_connection_sends_its_thinking_depth() -> None:
    provider = ModelProvider(
        name="Strata",
        kind="strata",
        base_url=None,
        model_id="Muse-Glimmer",
        locality="device",
        config_json={"reasoning_effort": "low"},
    )

    async def build() -> Any:
        return await make_llm_factory(MemoryStore(), MlxLocalRuntime())(provider, "Muse-Glimmer")

    llm = asyncio.run(build())
    assert isinstance(llm, OpenAIChatLLM)
    assert llm.reasoning_effort == "low"
    assert str(llm.client.base_url) == "http://127.0.0.1:8080/v1/"
