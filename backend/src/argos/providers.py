"""Model connections: where each one runs (locality), its price table and the LLM adapter
for it. API keys come only from the secret store; ambient environment keys are never read
(every SDK client gets its key and base URL explicitly)."""

import asyncio
import ipaddress
import logging
import re
import time
from collections.abc import Awaitable, Callable, Iterable
from typing import Any, Literal, cast
from urllib.parse import urlsplit

import httpx2

from argos import ant_login
from argos.keychain import SecretStore, provider_key
from argos.models import ModelProvider
from argos.runtime import (
    LLM,
    AnthropicLLM,
    ClaudeCodeAdapter,
    CliRunner,
    CodexAdapter,
    LLMError,
    MlxChatLLM,
    MlxLocalRuntime,
    OpenAIChatLLM,
    subprocess_runner,
)

Kind = Literal["mlx_local", "ollama", "openai", "anthropic", "claude_code", "codex", "strata"]
Locality = Literal["device", "lan", "cloud"]

DEFAULT_URLS: dict[str, str] = {
    "ollama": "http://127.0.0.1:11434/v1",
    "strata": "http://127.0.0.1:8080/v1",  # github.com/Niko1221/Strata
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com",
}
log = logging.getLogger(__name__)
_CGNAT = ipaddress.ip_network("100.64.0.0/10")  # Tailscale addresses


def locality(kind: str, base_url: str | None) -> Locality:
    """In-app MLX runs on this Mac; Anthropic and the agent CLIs always reach the cloud.
    URL providers go by host: loopback = this Mac, private/Tailscale/.local = my network."""
    if kind == "mlx_local":
        return "device"
    if kind in ("anthropic", "claude_code", "codex"):
        return "cloud"
    host = (urlsplit(base_url or DEFAULT_URLS.get(kind, "")).hostname or "").lower()
    if host == "localhost" or host.endswith(".localhost"):
        return "device"
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return "lan" if host.endswith((".local", ".ts.net", ".lan", ".home.arpa")) else "cloud"
    if ip.is_loopback:
        return "device"
    if ip.is_private or ip.is_link_local or ip in _CGNAT:
        return "lan"
    return "cloud"


def _obj(value: Any) -> dict[str, Any]:
    return cast(dict[str, Any], value) if isinstance(value, dict) else {}


def ollama_root(base_url: str | None) -> str:
    """The Ollama server's own API root (its OpenAI-compatible URL ends in /v1)."""
    url = (base_url or DEFAULT_URLS["ollama"]).rstrip("/")
    return url.removesuffix("/v1")


CANNOT_THINK = {"values": [False]}
_CLOUD_SUFFIX = re.compile(r"[-:]cloud$")


class LocalityProbe:
    """Where a model runs, worked out when it is used: from the connection's kind and
    current URL (never the stored locality column) and, for Ollama, from the server's own
    model list: /api/tags marks a cloud model ("gpt-oss:120b-cloud") with remote_host,
    which runs on ollama.com even through a server on this Mac. Fails closed: an Ollama
    model the list does not show as local (server down, unknown name or alias) counts as
    cloud. `transport` is the HTTP transport for Ollama's native API (tests pass a fake)."""

    def __init__(
        self,
        transport: httpx2.AsyncBaseTransport | None = None,
        ttl: float = 60.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.transport = transport
        self.ttl = ttl
        self.clock = clock
        # root -> (checked at, names of models that run on that server); None: unknown
        self._local: dict[str, tuple[float, frozenset[str] | None]] = {}
        # (root, model) -> how it can think, as /api/show writes it (efforts.py reads it)
        self.thinking: dict[tuple[str, str], Any] = {}

    async def _fetch(self, root: str) -> None:
        try:
            async with httpx2.AsyncClient(transport=self.transport, timeout=2.0) as http:
                response = await http.get(f"{root}/api/tags")
            response.raise_for_status()
            models = _obj(response.json())["models"]
            rows = [_obj(m) for m in cast(list[Any], models)]
            for m in rows:  # the list only says whether
                told, key = m.get("capabilities"), (root, str(m.get("name")))
                if isinstance(told, list) and "thinking" not in told:
                    self.thinking[key] = CANNOT_THINK
                elif told and self.thinking.get(key) == CANNOT_THINK:  # another one by now
                    del self.thinking[key]
            names: frozenset[str] | None = frozenset(
                str(m.get(key))
                for m in rows
                if not m.get("remote_host")
                for key in ("name", "model")
                if m.get(key)
            )
        except Exception as exc:
            log.info("ollama model list unavailable at %s: %s", root, type(exc).__name__)
            names = None
        self._local[root] = (self.clock(), names)

    async def refresh(self, providers: Iterable[ModelProvider]) -> None:
        roots = {ollama_root(p.base_url) for p in providers if p.kind == "ollama"}
        now = self.clock()

        def stale(root: str) -> bool:
            at, names = self._local.get(root, (0.0, None))
            return names is None or now - at > self.ttl  # an unknown list is asked again

        await asyncio.gather(*(self._fetch(r) for r in roots if stale(r)))

    def __call__(self, provider: ModelProvider, model_id: str) -> Locality:
        if provider.kind == "ollama":
            names = self._local.get(ollama_root(provider.base_url), (0.0, None))[1]
            tagged = model_id if ":" in model_id else f"{model_id}:latest"
            local = names is not None and (model_id in names or tagged in names)
            if _CLOUD_SUFFIX.search(model_id) or not local:
                return "cloud"
        return locality(provider.kind, provider.base_url)


def price(
    provider: ModelProvider, model_id: str, input_tokens: int, output_tokens: int, where: str
) -> float:
    """USD for one call. config_json.prices: {model or "*": {input, output}} per 1M tokens.
    Calls that do not reach the cloud (`where`) cost nothing."""
    if where != "cloud":
        return 0.0
    prices = _obj((provider.config_json or {}).get("prices"))
    entry = _obj(prices.get(model_id) or prices.get("*"))
    return (
        input_tokens * float(entry.get("input", 0)) + output_tokens * float(entry.get("output", 0))
    ) / 1_000_000


# Builds the LLM for a provider and model; tests swap it for fakes (app.state.llm_factory).
LLMFactory = Callable[[ModelProvider, str], Awaitable[LLM]]


def make_llm_factory(
    secrets: SecretStore, mlx: MlxLocalRuntime, cli_runner: CliRunner = subprocess_runner
) -> LLMFactory:
    async def build(provider: ModelProvider, model_id: str) -> LLM:
        config = provider.config_json or {}
        max_tokens = config.get("max_tokens")
        if provider.kind in ("openai", "ollama", "strata"):
            from openai import AsyncOpenAI

            key = await secrets.get(provider_key(provider.id))
            client = AsyncOpenAI(
                # Ollama ignores the key, but the SDK needs one; never the environment's.
                api_key=key or "unused",
                base_url=provider.base_url or DEFAULT_URLS[provider.kind],
            )
            # Strata thinks at its model's own depth (Muse: very deep) unless told.
            effort = config.get("reasoning_effort") if provider.kind == "strata" else None
            return OpenAIChatLLM(client, model_id, max_tokens, effort)
        if provider.kind == "anthropic":
            from anthropic import AsyncAnthropic

            if config.get("auth") == "ant":
                signed = await asyncio.to_thread(ant_login.credentials)
                # The sign-in token only ever goes to Anthropic, never to a typed address.
                client = AsyncAnthropic(credentials=signed, base_url=DEFAULT_URLS["anthropic"])
                return AnthropicLLM(client, model_id, max_tokens)
            key = await secrets.get(provider_key(provider.id))
            if not key:
                raise LLMError("no API key saved for this connection")
            client = AsyncAnthropic(
                api_key=key, base_url=provider.base_url or DEFAULT_URLS["anthropic"]
            )
            return AnthropicLLM(client, model_id, max_tokens)
        if provider.kind == "mlx_local":
            return MlxChatLLM(mlx, mlx.resolve(model_id))
        if provider.kind == "claude_code":
            return ClaudeCodeAdapter(model_id, cli_runner)
        if provider.kind == "codex":
            return CodexAdapter(model_id, cli_runner)
        raise ValueError(f"unknown provider kind {provider.kind}")

    return build
