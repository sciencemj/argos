"""Model providers (PLAN Phase 20): named Ollama, OpenAI(-compatible), Anthropic or Google
(Gemini API) servers that agents and the inbox classifier choose between.

Rows live in `model_provider`; API keys live in the macOS Keychain. Runtime code reads a
`ProviderConfig` snapshot from `Settings.model_providers`, so sync builders such as
`agents.build_adapter` need no database session."""

import asyncio
import ipaddress
import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal, Protocol, cast
from urllib.parse import urlsplit

import httpx2
import keyring
import keyring.errors
from anthropic import AsyncAnthropic
from google import genai
from google.genai import types as genai_types
from openai import AsyncOpenAI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from argos.models import ModelProvider

if TYPE_CHECKING:
    from argos.config import Settings

type ProviderKind = Literal["ollama", "openai", "anthropic", "google"]
# "mlx": the in-app MLX models (local_mlx.py); "claude_code"/"codex": the signed-in
# Claude Code and Codex CLIs. Connections nobody creates or edits.
type RuntimeKind = ProviderKind | Literal["mlx", "claude_code", "codex"]
type Locality = Literal["device", "network", "cloud"]

LOCALITY_ORDER: tuple[Locality, ...] = ("device", "network", "cloud")
# Home networks and Tailscale (CGNAT): "my network", not the internet. Spelled out
# because ipaddress's is_private also covers documentation ranges.
NETWORKS = tuple(
    ipaddress.ip_network(n)
    for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10", "fc00::/7")
)
NETWORK_SUFFIXES = (".ts.net", ".local")
LIST_TIMEOUT = 5
KEYCHAIN_SERVICE = "Argos model provider API key"
log = logging.getLogger(__name__)
DEFAULT_NAME = "이 Mac"
DEFAULT_BASE_URL = "http://127.0.0.1:11434/v1"
ANTHROPIC_VERSION = "2023-06-01"  # the Messages API version header
GOOGLE_BASE_URL = "https://generativelanguage.googleapis.com"
GOOGLE_API_VERSION = "v1beta"
# Suffixes a pasted Gemini address may carry; the stored form is the bare root.
GOOGLE_SUFFIXES = (f"/{GOOGLE_API_VERSION}/openai", f"/{GOOGLE_API_VERSION}", "/v1")


class ProviderError(Exception):
    """The server could not be reached or answered something unexpected."""


class ProviderNoModelList(ProviderError):
    """The server answers but has no model list (GET /models is 404), e.g. W&B Forge's
    training endpoint: it still serves chat completions for models named by hand."""


class ProviderUnreachable(ProviderError):
    """No answer at all: the server is down or the address is wrong."""


@dataclass(frozen=True)
class ProviderConfig:
    id: str
    name: str
    kind: RuntimeKind
    base_url: str  # up to and including /v1; Anthropic, Google: the root (SDKs add the version)
    api_key: str | None = field(repr=False)
    locality: Locality
    is_default: bool


@dataclass(frozen=True)
class ProviderModel:
    name: str
    remote: bool  # Ollama "*-cloud" models run on ollama.com
    parameter_size: str | None
    decision: bool = False  # Ollama decision models: classify only, cannot chat


def normalize_base_url(kind: ProviderKind, url: str) -> str:
    """http(s) only, no trailing slash; Ollama addresses get their /v1, Anthropic ones lose
    it (its SDK adds /v1 itself) and Google ones lose /v1beta(/openai) (likewise)."""
    url = url.strip().rstrip("/")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("주소는 http:// 또는 https://로 시작해야 해요")
    if kind == "ollama" and not url.endswith("/v1"):
        url += "/v1"
    if kind == "anthropic":
        url = url.removesuffix("/v1")
    if kind == "google":
        for suffix in GOOGLE_SUFFIXES:
            if url.endswith(suffix):
                url = url.removesuffix(suffix)
                break
    return url


def locality_of(base_url: str) -> Locality:
    host = (urlsplit(base_url).hostname or "").lower()
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        if host == "localhost":
            return "device"
        return "network" if host.endswith(NETWORK_SUFFIXES) else "cloud"
    if ip.is_loopback:
        return "device"
    return "network" if any(ip in n for n in NETWORKS) else "cloud"


def effective_locality(computed: Locality, strict: Locality | None) -> Locality:
    """The user may mark a provider stricter than its address says, never looser."""
    if strict is None:
        return computed
    return strict if LOCALITY_ORDER.index(strict) > LOCALITY_ORDER.index(computed) else computed


def unreachable_text(p: ProviderConfig) -> str:
    return f"{p.name}에 연결할 수 없어요 ({p.base_url})"


def openai_base_url(p: ProviderConfig) -> str:
    """Where the OpenAI SDK talks to the provider: Anthropic answers OpenAI-style requests
    at its /v1 and Gemini at /v1beta/openai (their compatibility layers), so the classifier,
    summaries and plain chat work there too."""
    if p.kind == "anthropic":
        return f"{p.base_url}/v1"
    if p.kind == "google":
        return f"{p.base_url}/{GOOGLE_API_VERSION}/openai"
    return p.base_url


def chat_client(p: ProviderConfig, *, timeout: float, max_retries: int) -> AsyncOpenAI:
    # The SDK refuses an empty key; Ollama and most local servers ignore it.
    return AsyncOpenAI(
        base_url=openai_base_url(p),
        api_key=p.api_key or "none",
        timeout=timeout,
        max_retries=max_retries,
    )


def anthropic_client(p: ProviderConfig, *, timeout: float, max_retries: int) -> AsyncAnthropic:
    """Anthropic's own Messages API. The key comes from the Keychain only: an explicit
    value keeps the SDK from reading ANTHROPIC_API_KEY out of the environment."""
    return AsyncAnthropic(
        base_url=p.base_url, api_key=p.api_key or "", timeout=timeout, max_retries=max_retries
    )


def gemini_client(p: ProviderConfig, *, timeout: float, max_retries: int) -> genai.Client:
    """Google's own Gemini API (google-genai SDK), with an AI Studio API key from the
    Keychain. Explicit key and `vertexai=False` keep the SDK from reading GOOGLE_API_KEY /
    GOOGLE_GENAI_USE_VERTEXAI out of the environment; without a key the SDK would fall back
    to GEMINI_API_KEY / GOOGLE_API_KEY, so a keyless provider is refused here."""
    if not p.api_key:
        raise ValueError("Google provider requires an API key")
    retry = genai_types.HttpRetryOptions(attempts=max_retries + 1)
    options = genai_types.HttpOptions(
        base_url=f"{p.base_url}/",
        api_version=GOOGLE_API_VERSION,
        timeout=int(timeout * 1000),  # milliseconds
        retry_options=retry,
    )
    return genai.Client(vertexai=False, api_key=p.api_key, http_options=options)


def private_client(p: ProviderConfig, *, timeout: float) -> AsyncOpenAI:
    """For private chat (PLAN Phase 21): no proxy from the environment or macOS settings
    (it would see the whole conversation) and no redirects (they would resend it)."""
    http = httpx2.AsyncClient(timeout=timeout, trust_env=False, follow_redirects=False)
    return AsyncOpenAI(
        base_url=openai_base_url(p), api_key=p.api_key or "none", max_retries=0, http_client=http
    )


def _root(p: ProviderConfig) -> str:
    return p.base_url.removesuffix("/v1")


async def _get_json(
    url: str, headers: dict[str, str] | None = None, params: dict[str, str] | None = None
) -> Any:
    try:
        async with httpx2.AsyncClient(timeout=LIST_TIMEOUT, follow_redirects=False) as http:
            response = await http.get(url, headers=headers, params=params)
            if response.status_code == 404:
                raise ProviderNoModelList(f"{url} has no model list")
            response.raise_for_status()
            return response.json()
    except ProviderNoModelList:
        raise
    except Exception as exc:
        raise ProviderError(f"cannot reach {url}: {type(exc).__name__}") from exc


async def list_models(p: ProviderConfig, *, decision: bool = False) -> list[ProviderModel]:
    """Chat-capable models (plus Ollama decision models when `decision`), sorted local
    first. Raises ProviderError when the server cannot be reached."""
    if p.kind == "anthropic":
        headers = {"anthropic-version": ANTHROPIC_VERSION}
        if p.api_key:
            headers["x-api-key"] = p.api_key
        data = await _get_json(f"{p.base_url}/v1/models", headers, {"limit": "1000"})
        try:
            names = sorted(str(m["id"]) for m in data["data"])
        except (KeyError, TypeError) as exc:
            raise ProviderError("unexpected /v1/models answer") from exc
        return [ProviderModel(name, False, None) for name in names]
    if p.kind == "google":
        return await _google_models(p)
    if p.kind == "openai":
        headers = {"Authorization": f"Bearer {p.api_key}"} if p.api_key else None
        data = await _get_json(f"{p.base_url}/models", headers)
        try:
            names = sorted(str(m["id"]) for m in data["data"])
        except (KeyError, TypeError) as exc:
            raise ProviderError("unexpected /models answer") from exc
        return [ProviderModel(name, False, None) for name in names]
    data = await _get_json(f"{_root(p)}/api/tags")
    models: list[ProviderModel] = []
    for m in cast(list[dict[str, Any]], data.get("models", [])):
        capabilities: list[str] | None = m.get("capabilities")
        is_decision = capabilities is not None and "decision" in capabilities
        if capabilities is not None and "completion" not in capabilities:
            if not (decision and is_decision):
                continue
        details: dict[str, Any] = m.get("details") or {}
        models.append(
            ProviderModel(
                name=str(m["name"]),
                remote=bool(m.get("remote_host")),
                parameter_size=details.get("parameter_size") or None,
                decision=is_decision,
            )
        )
    return sorted(models, key=lambda m: (m.remote, m.name))


async def _google_models(p: ProviderConfig) -> list[ProviderModel]:
    """Gemini models that can chat (generateContent), following the page tokens. The key
    goes in a header, never in the URL (it would land in logs)."""
    headers = {"x-goog-api-key": p.api_key} if p.api_key else None
    names: list[str] = []
    token = ""
    for _ in range(20):  # pages of 1000; far more than Google lists
        params = {"pageSize": "1000"}
        if token:
            params["pageToken"] = token
        data = await _get_json(f"{p.base_url}/{GOOGLE_API_VERSION}/models", headers, params)
        try:
            for m in cast(list[dict[str, Any]], data.get("models", [])):
                methods = cast(list[str], m.get("supportedGenerationMethods") or [])
                if "generateContent" in methods:
                    names.append(str(m["name"]).removeprefix("models/"))
            token = str(data.get("nextPageToken") or "")
        except (KeyError, TypeError, AttributeError) as exc:
            raise ProviderError(f"unexpected /{GOOGLE_API_VERSION}/models answer") from exc
        if not token:
            break
    return [ProviderModel(name, False, None) for name in sorted(set(names))]


_VISION: dict[tuple[str, str], bool] = {}


async def vision(p: ProviderConfig, model: str) -> bool:
    """Whether the model takes images. Ollama says so in /api/show; when that fails
    the server decides (True, not cached). OpenAI-compatible servers do not say: the
    agent's send_images switch decides instead. Claude and Gemini models all take images."""
    if p.kind in ("anthropic", "google"):
        return True
    if p.kind != "ollama":
        return False
    key = (p.base_url, model)
    if key not in _VISION:
        try:
            async with httpx2.AsyncClient(timeout=LIST_TIMEOUT, follow_redirects=False) as http:
                response = await http.post(f"{_root(p)}/api/show", json={"model": model})
                response.raise_for_status()
                capabilities = cast(list[str], response.json().get("capabilities") or [])
        except (httpx2.HTTPError, ValueError):
            return True
        _VISION[key] = "vision" in capabilities
    return _VISION[key]


def cloud_model_name(model: str) -> bool:
    """Ollama's cloud models by name: `name:cloud` or a tag ending in `-cloud`."""
    _, _, tag = model.rpartition(":")
    return ":" in model and (tag == "cloud" or tag.endswith("-cloud"))


async def remote_host(p: ProviderConfig, model: str) -> str | None:
    """Where an Ollama model really runs: its remote_host (ollama.com for cloud models,
    whatever the local name), or None. Not cached; any failure raises ProviderError so
    callers refuse rather than guess."""
    try:
        async with httpx2.AsyncClient(timeout=LIST_TIMEOUT, follow_redirects=False) as http:
            response = await http.post(f"{_root(p)}/api/show", json={"model": model})
            response.raise_for_status()
            host = response.json().get("remote_host")
    except httpx2.TransportError as exc:
        raise ProviderUnreachable(f"cannot reach {_root(p)}: {type(exc).__name__}") from exc
    except Exception as exc:
        raise ProviderError(f"cannot ask {_root(p)} about the model: {type(exc).__name__}") from exc
    return str(host) if host else None


class KeyStore(Protocol):
    def get(self, provider_id: str, /) -> str | None: ...
    def set(self, provider_id: str, key: str, /) -> None: ...
    def delete(self, provider_id: str, /) -> None: ...


class Keychain:
    """Provider API keys in the macOS Keychain, one item per provider id."""

    def get(self, provider_id: str) -> str | None:
        return keyring.get_password(KEYCHAIN_SERVICE, provider_id)

    def set(self, provider_id: str, key: str) -> None:
        # keyring replaces a macOS item by deleting it first; skip when unchanged.
        if self.get(provider_id) != key:
            keyring.set_password(KEYCHAIN_SERVICE, provider_id, key)

    def delete(self, provider_id: str) -> None:
        if self.get(provider_id) is not None:
            keyring.delete_password(KEYCHAIN_SERVICE, provider_id)


# --- the snapshot runtime code reads ----------------------------------------------------

# Downloaded in-app MLX models (Settings → 인박스 분류) as one more chat connection: it
# runs inside Argos, so its text never leaves this Mac (private chat may use it). Not a
# `model_provider` row: it cannot be renamed, edited or deleted, and has no address.
MLX_PROVIDER_ID = "mlx"
MLX_PROVIDER = ProviderConfig(MLX_PROVIDER_ID, "이 Mac (MLX)", "mlx", "", None, "device", False)
# The Claude Code and Codex CLIs (their own sign-in, agents.py adapters) as connections
# default chat and bots pick models from, like any other. No row, no address, no key.
CLAUDE_PROVIDER_ID = "claude-code"
CODEX_PROVIDER_ID = "codex"
CLAUDE_PROVIDER = ProviderConfig(
    CLAUDE_PROVIDER_ID, "Claude Code", "claude_code", "", None, "cloud", False
)
CODEX_PROVIDER = ProviderConfig(CODEX_PROVIDER_ID, "Codex", "codex", "", None, "cloud", False)
BUILT_IN = {p.id: p for p in (MLX_PROVIDER, CLAUDE_PROVIDER, CODEX_PROVIDER)}
CLI_KINDS = ("claude_code", "codex")


def resolve(settings: "Settings", provider_id: str | None) -> ProviderConfig:
    """The chosen provider; a missing or deleted choice falls back to the default."""
    if provider_id in BUILT_IN:
        return BUILT_IN[provider_id]
    for p in settings.model_providers:
        if p.id == provider_id:
            return p
    return _default(settings)


def classifier_provider(settings: "Settings") -> ProviderConfig:
    """Where the Ollama classifier (and the built-in local agent) run."""
    return resolve(settings, settings.classifier_provider_id)


def classifier_writer(settings: "Settings", *, if_unknown: str = "") -> str:
    """The model that writes for the classifier (LMS summaries, course matching), ""
    for none. Off: none, whatever title model is left. A chat model: itself (a title
    model left from an earlier decision model is stale). A decision model (Tev1): its
    title model, or none; a decision model is never asked to write. Hermes only chats.
    Not known yet whether the model is a decision model (classifier_decision None: .env
    or saved before Argos recorded it, until api.settle_classifier_kind asks Ollama):
    `if_unknown`, by default none."""
    model = settings.classifier_model
    if not model:
        return ""
    if settings.classifier_provider == "hermes":
        return model
    if settings.classifier_decision is None:
        return if_unknown
    if settings.classifier_decision:
        return settings.classifier_title_model
    return model


def _default(settings: "Settings") -> ProviderConfig:
    for p in settings.model_providers:
        if p.is_default:
            return p
    # Before the snapshot is loaded (and in tests that build Settings directly): the
    # address .env gives, as the pre-provider code used it.
    base = settings.classifier_base_url or DEFAULT_BASE_URL
    key = settings.classifier_api_key.get_secret_value() if settings.classifier_api_key else None
    return ProviderConfig("", DEFAULT_NAME, "ollama", base, key, locality_of(base), True)


def with_providers(settings: "Settings", loaded: tuple[ProviderConfig, ...]) -> "Settings":
    return settings.model_copy(update={"model_providers": loaded})


async def ensure_default_provider(
    session: AsyncSession, base: "Settings", keychain: KeyStore
) -> None:
    """First start after the upgrade (or ever): make "이 Mac" from what .env says. A Hermes
    classifier's address and key are Hermes's, so they stay out of it."""
    from argos import services

    if await session.scalar(select(ModelProvider.id).limit(1)) is not None:
        return
    ollama = base.classifier_provider == "ollama"
    url = (base.classifier_base_url if ollama else None) or DEFAULT_BASE_URL
    try:
        url = normalize_base_url("ollama", url)
    except ValueError:
        # Before providers a bad address only broke classification: keep starting.
        log.warning(
            "ARGOS_CLASSIFIER_BASE_URL is not an http(s) address; using %s", DEFAULT_BASE_URL
        )
        url = DEFAULT_BASE_URL
    key = base.classifier_api_key.get_secret_value() if ollama and base.classifier_api_key else None
    provider = await services.create_provider(
        session,
        {"name": DEFAULT_NAME, "kind": "ollama", "base_url": url, "has_api_key": key is not None},
        "system",
    )
    provider.is_default = True
    if key is not None:
        try:
            await asyncio.to_thread(keychain.set, provider.id, key)
        except keyring.errors.KeyringError:
            log.warning("could not store the classifier API key in the Keychain")
            provider.has_api_key = False
    await session.commit()


async def _read_key(keychain: KeyStore, row: ModelProvider) -> str | None:
    """A locked or denied Keychain must not stop the app: that provider runs keyless."""
    try:
        return await asyncio.to_thread(keychain.get, row.id)
    except keyring.errors.KeyringError:
        log.warning("could not read the API key of model provider %r", row.name)
        return None


async def load_providers(session: AsyncSession, keychain: KeyStore) -> tuple[ProviderConfig, ...]:
    rows = (await session.scalars(select(ModelProvider).order_by(ModelProvider.name))).all()
    loaded: list[ProviderConfig] = []
    for row in rows:
        key = await _read_key(keychain, row) if row.has_api_key else None
        locality = effective_locality(
            locality_of(row.base_url), cast(Locality | None, row.strict_locality)
        )
        kind = cast(ProviderKind, row.kind)
        loaded.append(
            ProviderConfig(row.id, row.name, kind, row.base_url, key, locality, row.is_default)
        )
    return tuple(loaded)
