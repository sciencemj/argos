"""The models a connection can run, asked of the provider when needed (never stored).
Answers (id, label, whether it says the model sees pictures, how it can think if it says so).
Failures are InvalidError
with a code the screens translate."""

import asyncio
import json
import re
from typing import Any, cast

import httpx2

from argos import ant_login, services
from argos.efforts import Steps, anthropic_steps
from argos.mlx_models import MlxChatModels
from argos.models import ModelProvider
from argos.providers import DEFAULT_URLS, locality, ollama_root
from argos.runtime import CliRunner, LLMError

Listed = list[tuple[str, str, bool, Steps | None]]

# `claude` has no command that lists models: the aliases `claude --help` (2.1) and its docs
# name. A full model name still works, typed.
CLAUDE_CODE_ALIASES = ("opus", "sonnet", "haiku", "fable")
# Kinds whose list is not everything they accept.
PARTIAL_KINDS = ("claude_code",)
TIMEOUT = 8.0
CLI_TIMEOUT = 20.0

# Model lists mix in models that cannot chat. A wrongly hidden one can still be typed.
_NOT_CHAT = re.compile(
    r"embed|whisper|moderation|transcribe|dall-e|gpt-image|\btts\b|\bsora\b|realtime|"
    r"^(babbage|davinci)-",
    re.I,
)


def _obj(value: Any) -> dict[str, Any]:
    return cast(dict[str, Any], value) if isinstance(value, dict) else {}


async def _get(
    url: str, transport: httpx2.AsyncBaseTransport | None, headers: dict[str, str]
) -> list[dict[str, Any]]:
    """The rows of a model list: {"data": [...]} (OpenAI) or {"models": [...]} (Ollama)."""
    async with httpx2.AsyncClient(transport=transport, timeout=TIMEOUT) as http:
        response = await http.get(url, headers=headers)
    if response.status_code in (401, 403):
        raise services.InvalidError("the provider refused the key", "models_auth")
    response.raise_for_status()
    body = _obj(response.json())
    rows = body["data"] if "data" in body else body["models"]
    return [_obj(row) for row in rows]


async def _anthropic(
    provider: ModelProvider, key: str | None, transport: httpx2.AsyncBaseTransport | None
) -> Listed:
    from anthropic import AsyncAnthropic, AuthenticationError, PermissionDeniedError

    http = httpx2.AsyncClient(transport=transport, timeout=TIMEOUT)
    if _obj(provider.config_json).get("auth") == "ant":
        signed = await asyncio.to_thread(ant_login.credentials)
        # The sign-in token only ever goes to Anthropic, never to a typed address.
        client = AsyncAnthropic(
            credentials=signed, base_url=DEFAULT_URLS["anthropic"], http_client=http, max_retries=0
        )
    elif key:
        base = provider.base_url or DEFAULT_URLS["anthropic"]
        client = AsyncAnthropic(api_key=key, base_url=base, http_client=http, max_retries=0)
    else:
        raise services.InvalidError("no API key", "models_auth")
    async with client:
        try:
            page = await client.models.list(limit=1000)
        except (AuthenticationError, PermissionDeniedError) as exc:
            raise services.InvalidError("the provider refused the key", "models_auth") from exc
    return [
        (
            m.id,
            m.display_name or m.id,
            bool(m.capabilities and m.capabilities.image_input.supported),
            anthropic_steps(m.id, m.capabilities),
        )
        for m in page.data
    ]


async def _codex(runner: CliRunner) -> Listed:
    async def read() -> str:
        return "".join([line async for line in runner(["codex", "debug", "models"], "")])

    rows = _obj(json.loads(await asyncio.wait_for(read(), CLI_TIMEOUT)))["models"]
    return [
        (str(m["slug"]), str(m.get("display_name") or m["slug"]), False, None)  # sent text only
        for m in (_obj(row) for row in rows)
        if m.get("visibility", "list") == "list"
    ]


def _sees(row: dict[str, Any]) -> bool:
    """Ollama lists `capabilities`; OpenRouter and others `architecture.input_modalities`."""
    told = row.get("capabilities"), _obj(row.get("architecture")).get("input_modalities")
    return any(isinstance(t, list) and ("vision" in t or "image" in t) for t in told)


async def list_models(
    provider: ModelProvider,
    key: str | None,
    *,
    transport: httpx2.AsyncBaseTransport | None,
    cli_runner: CliRunner,
    mlx: MlxChatModels,
) -> Listed:
    kind = provider.kind
    if kind == "claude_code":
        return [(name, name, False, None) for name in CLAUDE_CODE_ALIASES]
    if kind == "mlx_local":
        return [
            (m.repo, m.label, mlx.sees(m), None)
            for m in mlx.catalog.values()
            if m.role == "chat" and mlx.downloaded(m.key)
        ]
    if kind == "strata" and locality(kind, provider.base_url) == "cloud":
        raise services.InvalidError("Strata runs on this Mac or my network", "strata_address")
    try:
        if kind == "codex":
            return await _codex(cli_runner)
        if kind == "anthropic":
            return await _anthropic(provider, key, transport)
        if kind == "ollama":
            rows = await _get(f"{ollama_root(provider.base_url)}/api/tags", transport, {})
            found = {str(r["name"]): _sees(r) for r in rows}
        else:
            base = (provider.base_url or DEFAULT_URLS[kind]).rstrip("/")
            headers = {"Authorization": f"Bearer {key}"} if key else {}
            rows = await _get(f"{base}/models", transport, headers)
            found = {str(r["id"]): _sees(r) for r in rows}
        return [(n, n, found[n], None) for n in sorted(found) if not _NOT_CHAT.search(n)]
    except services.InvalidError:
        raise
    except LLMError as exc:  # not signed in, or the CLI is missing or too old
        code = "models_auth" if kind == "anthropic" else "models_unreachable"
        raise services.InvalidError(str(exc), code) from exc
    except Exception as exc:  # down, timed out, not a model list
        raise services.InvalidError("the model list is unavailable", "models_unreachable") from exc
