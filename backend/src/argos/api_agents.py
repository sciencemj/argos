"""Runtime API: model connections, the router, budgets, chat turns, runs and approvals."""

import asyncio
import contextlib
import json
import re
from collections.abc import Awaitable, Callable, Set
from pathlib import Path
from typing import Annotated, Any, Literal, cast
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import FileResponse
from sqlalchemy import ColumnElement, delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from argos import (
    budgets,
    call_markup,
    drafts,
    images,
    knowledge,
    mlx_voice,
    model_move,
    privacy,
    services,
    today,
)
from argos.ant_login import AntLogin
from argos.api import USER, HubDep, Session
from argos.efforts import Efforts
from argos.i18n import t
from argos.keychain import SecretStore, provider_key
from argos.mcp_server import MCP_ACTION, run_approved
from argos.mlx_models import (
    ChatModel,
    MlxChatModels,
    MlxDownloads,
    ModelsLocation,
    fit,
    ram_bytes,
    recommended,
    with_settings,
)
from argos.model_list import PARTIAL_KINDS, list_models
from argos.models import (
    AgentRun,
    AgentRunStep,
    Approval,
    ArtifactState,
    Bot,
    BudgetPolicy,
    Message,
    MessageThoughts,
    ModelProvider,
    Space,
    Task,
    new_id,
)
from argos.providers import locality
from argos.router import (
    RouteDecision,
    RouterConfig,
    TierTarget,
    load_config,
    route,
    save_config,
)
from argos.runner import ACTIVE, Runner
from argos.runtime import (
    MLX_CHAT_SETTING,
    VISION,
    MlxLocalRuntime,
    images_for,
)
from argos.schemas import (
    AntStatus,
    ApprovalOut,
    ApprovalResolve,
    ArtifactStateIn,
    ArtifactStateOut,
    BudgetOut,
    BudgetPatch,
    BudgetUsage,
    DeleteModelsIn,
    DownloadedModelOut,
    ImageOut,
    MessageIn,
    MessageOut,
    MlxChatConfig,
    MlxMemoryOut,
    MlxModelOut,
    MlxModelsOut,
    ModelsLocationIn,
    ModelsLocationOut,
    ModelStore,
    PostedOut,
    ProviderIn,
    ProviderModel,
    ProviderModels,
    ProviderOut,
    ProviderPatch,
    ProviderProbe,
    RepeatingIn,
    RunOut,
    StepOut,
    ThreadOut,
    VoiceConfig,
)
from argos.tools import MAX_ARTIFACT_STATE, ToolRegistry
from argos.ws import Hub

router = APIRouter(prefix="/api/v1")


def _secrets(request: Request) -> SecretStore:
    return request.app.state.secrets


def _runner(request: Request) -> Runner:
    return request.app.state.runner


def _runtime(request: Request) -> MlxLocalRuntime:
    return request.app.state.mlx


def _mlx(request: Request) -> MlxChatModels:
    return request.app.state.mlx_models


Secrets = Annotated[SecretStore, Depends(_secrets)]


def _efforts(request: Request) -> Efforts:
    return request.app.state.efforts


RuntimeDep = Annotated[MlxLocalRuntime, Depends(_runtime)]
EffortsDep = Annotated[Efforts, Depends(_efforts)]
MlxDep = Annotated[MlxChatModels, Depends(_mlx)]
RunnerDep = Annotated[Runner, Depends(_runner)]


def _check_url(url: str | None) -> None:
    if url is not None and urlsplit(url).scheme not in ("http", "https"):
        raise services.InvalidError("base_url must be an http(s) URL", "bad_url")


def _picture_model(
    provider: ModelProvider, store: MlxChatModels, mlx: MlxLocalRuntime
) -> str | None:
    """The model of `provider` a routed turn with pictures runs on: its default when it
    reads them, else (the in-app connection) the first downloaded chat model that does."""
    names = [provider.model_id]
    if provider.kind == "mlx_local":
        names += [
            m.repo for m in store.catalog.values() if m.role == "chat" and store.downloaded(m.key)
        ]
    return next((n for n in names if images_for(provider.kind, n, mlx)), None)


async def _provider_out(
    provider: ModelProvider, secrets: SecretStore, efforts: Efforts, store: MlxChatModels
) -> ProviderOut:
    out = ProviderOut.model_validate(provider)
    out.has_key = bool(await secrets.get(provider_key(provider.id)))
    steps = efforts.of(provider, provider.model_id)
    out.efforts, out.effort_default = steps.steps, steps.default
    out.images = _picture_model(provider, store, efforts.mlx) is not None
    return out


# Providers ------------------------------------------------------------------------------


@router.get("/providers")
async def list_providers(
    session: Session, secrets: Secrets, efforts: EffortsDep, store: MlxDep
) -> list[ProviderOut]:
    rows = await session.scalars(select(ModelProvider).order_by(ModelProvider.created_at))
    return [await _provider_out(p, secrets, efforts, store) for p in rows]


@router.post("/providers", status_code=201)
async def create_provider(
    body: ProviderIn,
    session: Session,
    hub: HubDep,
    secrets: Secrets,
    efforts: EffortsDep,
    store: MlxDep,
) -> ProviderOut:
    _check_url(body.base_url)
    data = body.model_dump(exclude={"api_key"})
    data["locality"] = locality(body.kind, body.base_url)
    provider = await services.create(session, hub, ModelProvider, data, USER)
    if body.api_key:
        await secrets.set(provider_key(provider.id), body.api_key)
    return await _provider_out(provider, secrets, efforts, store)


@router.patch("/providers/{provider_id}")
async def update_provider(
    provider_id: str,
    body: ProviderPatch,
    session: Session,
    hub: HubDep,
    secrets: Secrets,
    efforts: EffortsDep,
    store: MlxDep,
) -> ProviderOut:
    changes = body.model_dump(exclude_unset=True, exclude={"api_key"})
    if "base_url" in changes:
        _check_url(changes["base_url"])
        current = await session.get(ModelProvider, provider_id)
        if current is None:
            raise services.NotFoundError(f"model_provider {provider_id} not found")
        changes["locality"] = locality(current.kind, changes["base_url"])
    provider = await services.update(session, hub, ModelProvider, provider_id, changes, USER)
    if body.api_key is not None:
        if body.api_key:
            await secrets.set(provider_key(provider_id), body.api_key)
        else:
            await secrets.delete(provider_key(provider_id))
    return await _provider_out(provider, secrets, efforts, store)


@router.delete("/providers/{provider_id}", status_code=204)
async def delete_provider(
    provider_id: str, session: Session, hub: HubDep, secrets: Secrets
) -> None:
    await services.delete(session, hub, ModelProvider, provider_id, USER)
    await secrets.delete(provider_key(provider_id))


# Models a connection can run ---------------------------------------------------------------


async def _models_out(
    request: Request, provider: ModelProvider, key: str | None, default: str | None = None
) -> ProviderModels:
    """The provider's own list. With a `default` (a saved connection) that model is always
    first, and a list that fails leaves it alone with the reason instead of an error."""
    state = request.app.state
    error: str | None = None
    try:
        listed = await list_models(
            provider,
            key,
            transport=state.locality.transport,  # tests give it a fake
            cli_runner=state.cli_runner,
            mlx=state.mlx_models,
        )
    except services.InvalidError as exc:
        if default is None:
            raise
        listed, error = [], exc.code
    if default is not None and not state.mlx_models.is_router(default):
        first = next((row for row in listed if row[0] == default), (default, default, False, None))
        listed = [first] + [row for row in listed if row[0] != default]
    await state.locality.refresh([provider])
    for name, _, _, told in listed:
        if told is not None:
            state.efforts.tell(provider, name, told)
    steps = {name: state.efforts.of(provider, name) for name, _, _, _ in listed}
    return ProviderModels(
        models=[
            ProviderModel(
                id=name,
                label=label,
                locality=state.locality(provider, name),
                efforts=steps[name].steps,
                effort_default=steps[name].default,
                images=images_for(provider.kind, name, state.mlx),
                vision=vision,
            )
            for name, label, vision, _ in listed
        ],
        complete=error is None and provider.kind not in PARTIAL_KINDS,
        error=error,
    )


@router.post("/providers/models")
async def probe_models(body: ProviderProbe, request: Request, secrets: Secrets) -> ProviderModels:
    """What a connection being typed can run; also shows that its address and key work."""
    _check_url(body.base_url)
    key = body.api_key
    if not key and body.provider_id:
        key = await secrets.get(provider_key(body.provider_id))
    provider = ModelProvider(
        kind=body.kind, base_url=body.base_url, config_json=body.config_json, model_id=""
    )
    return await _models_out(request, provider, key)


@router.get("/providers/{provider_id}/models")
async def provider_models(
    provider_id: str, request: Request, session: Session, secrets: Secrets
) -> ProviderModels:
    provider = await session.get(ModelProvider, provider_id)
    if provider is None:
        raise services.NotFoundError(f"model_provider {provider_id} not found")
    session.expunge(provider)
    await session.rollback()  # no transaction is held while the provider answers
    key = await secrets.get(provider_key(provider_id))
    return await _models_out(request, provider, key, provider.model_id)


# Claude API sign-in through the `ant` CLI -------------------------------------------------


async def _ant_out(ant: AntLogin) -> AntStatus:
    return AntStatus(
        installed=ant.installed(),
        signed_in=await ant.signed_in(),
        running=ant.running,
        failed=ant.failed,
    )


@router.get("/anthropic/login")
async def ant_status(request: Request) -> AntStatus:
    return await _ant_out(request.app.state.ant)


@router.post("/anthropic/login")
async def ant_login(request: Request) -> AntStatus:
    """Opens the browser with `ant auth login`; the status is asked again until it ends."""
    ant: AntLogin = request.app.state.ant
    if not ant.installed():
        raise services.InvalidError("the ant CLI is not installed", "ant_missing")
    if not ant.running:
        ant.running, ant.failed = True, False
        name = t("Anthropic 로그인", "Sign in to Anthropic")
        request.app.state.supervisor.start(name, ant.login())
    return await _ant_out(ant)


# Router -----------------------------------------------------------------------------------


@router.get("/router")
async def get_router(session: Session) -> RouterConfig:
    return await load_config(session)


@router.put("/router")
async def put_router(body: RouterConfig, session: Session, hub: HubDep) -> RouterConfig:
    ids = {body.provider_id} | {t.provider_id for t in body.tiers.values() if t is not None}
    ids.discard(None)
    found = set(await session.scalars(select(ModelProvider.id).where(ModelProvider.id.in_(ids))))
    if ids - found:
        raise services.NotFoundError("model connection not found", "no_provider")
    if body.adapter == "custom_model" and body.provider_id is None:
        raise services.InvalidError("pick the router's model connection", "router_provider")
    await save_config(session, hub, body, USER)
    return body


# In-app MLX chat and router models ------------------------------------------------------------


def _in_use(
    repo: str, mine: list[ModelProvider], config: RouterConfig, bot_models: set[str]
) -> bool:
    """An enabled connection runs it, or the router, a tier or a bot points at it."""
    ids = {p.id for p in mine}
    targets = [(config.provider_id, config.model_id)] + [
        (t.provider_id, t.model_id) for t in config.tiers.values() if t is not None
    ]
    return (
        repo in bot_models
        or any(p.enabled for p in mine)
        # A target with its own model does not run its connection's default.
        or any(model == repo or (model is None and pid in ids) for pid, model in targets)
    )


async def _bot_models(session: AsyncSession) -> set[str]:
    return {model for model in await session.scalars(select(Bot.model)) if model}


async def _mlx_providers(session: AsyncSession) -> list[ModelProvider]:
    rows = await session.scalars(
        select(ModelProvider)
        .where(ModelProvider.kind == "mlx_local")
        .order_by(ModelProvider.created_at)
    )
    return list(rows)


async def _mlx_out(session: AsyncSession, store: MlxChatModels) -> MlxModelsOut:
    providers = await _mlx_providers(session)
    config = await load_config(session)
    bot_models = await _bot_models(session)
    models: list[MlxModelOut] = []
    ram = ram_bytes()
    saved: Any = await services.get_setting(session, MLX_CHAT_SETTING)
    chosen = MlxChatConfig.model_validate(saved or {})
    catalog = {key: with_settings(m, chosen) for key, m in store.catalog.items()}
    picks = recommended(catalog, ram)
    for m in catalog.values():
        mine = [p for p in providers if p.model_id == m.repo]
        job = store.job(m.key)
        models.append(
            MlxModelOut(
                key=m.key,
                label=m.label,
                repo=m.repo,
                role=m.role,
                size=m.size,
                fit=fit(m, ram),
                family=m.family or m.label,
                variant=m.variant,
                quality=m.quality,
                verified=m.verified,
                recommended=m.key in picks,
                license=m.license,
                note=m.note,
                vision=store.sees(m),
                state=store.state(m.key),
                in_use=_in_use(m.repo, mine, config, bot_models),
                provider_id=mine[0].id if mine else None,
                job_id=job.id if job else None,
                extra_size=extra.file.size if (extra := store.lacks(m.key)) else 0,
                peak_memory=m.memory,
            )
        )
    return MlxModelsOut(unavailable=store.check(), models=models)


def _location_out(request: Request) -> ModelsLocationOut:
    location: ModelsLocation = request.app.state.models_location
    stores = _stores(request)
    return ModelsLocationOut(
        path=str(location.path),
        default_path=str(location.default),
        is_default=location.custom is None,
        missing=location.missing(),
        size=sum(
            model_move.downloaded_bytes(s.root() / k)
            for s in stores
            for k in s.catalog
            if s.downloaded(k)
        ),
        job_id=location.moving.id if location.busy() and location.moving else None,
    )


def _stores(request: Request) -> list[MlxDownloads[Any]]:
    state = request.app.state
    return [state.mlx_models, state.mlx_embeddings, state.mlx_voice]


@router.get("/mlx/location")
async def get_models_location(request: Request) -> ModelsLocationOut:
    return _location_out(request)


@router.put("/mlx/location")
async def set_models_location(body: ModelsLocationIn, request: Request) -> ModelsLocationOut:
    """Switches where the in-app models live, or starts moving them there (a job). The
    user's own setting: no agent tool or MCP call reaches it."""
    state = request.app.state
    model_move.change(
        state.models_location, _stores(request), state.mlx, state.supervisor, body.path, body.move
    )
    return _location_out(request)


async def _downloaded(
    session: AsyncSession, stores: list[MlxDownloads[Any]]
) -> list[DownloadedModelOut]:
    providers = await _mlx_providers(session)
    config = await load_config(session)
    bot_models = await _bot_models(session)
    search = await knowledge.config(session)
    voice = VoiceConfig.model_validate(await services.get_setting(session, mlx_voice.SETTING) or {})
    out: list[DownloadedModelOut] = []
    for store in stores:
        for key, model in store.catalog.items():
            if not store.downloaded(key):
                continue
            used_by: Any = None
            if isinstance(model, ChatModel):
                kind: Any = model.role
                mine = [p for p in providers if p.model_id == model.repo]
                if any(p.enabled for p in mine):
                    used_by = "connection"
                elif model.repo in bot_models:
                    used_by = "bot"
                elif _in_use(model.repo, mine, config, bot_models):
                    used_by = "router"
            elif store.folder == "mlx-embeddings":
                kind = "embeddings"
                used_by = (
                    "embeddings" if search.source == "mlx" and search.mlx_model == key else None
                )
            else:
                kind = "voice"
                used_by = "voice" if voice.model == key else None
            out.append(
                DownloadedModelOut(
                    store=cast(ModelStore, store.folder),
                    key=key,
                    label=model.label,
                    kind=kind,
                    size=model_move.downloaded_bytes(store.root() / key),
                    used_by=used_by,
                )
            )
    return out


@router.get("/mlx/downloaded")
async def list_downloaded_models(request: Request, session: Session) -> list[DownloadedModelOut]:
    """Every downloaded in-app model (chat, router, search, speech) with its size."""
    return await _downloaded(session, _stores(request))


@router.post("/mlx/downloaded/delete")
async def delete_downloaded_models(
    body: DeleteModelsIn, request: Request, session: Session
) -> list[DownloadedModelOut]:
    """Deletes the chosen models in one go, under the per-model rules: none may be in use,
    downloading or being moved, else nothing is deleted."""
    stores = {s.folder: s for s in _stores(request)}
    async with contextlib.AsyncExitStack() as held:
        for store in stores.values():  # every store's lock, always in the same order
            await held.enter_async_context(store.lock)
        for ref in body.models:
            store = stores[ref.store]
            store.entry(ref.key)
            store.refuse_while_moving()
            if store.job(ref.key) is not None:
                raise services.ConflictError("the model is still downloading", "mlx_downloading")
        listed = {(m.store, m.key): m for m in await _downloaded(session, list(stores.values()))}
        used = [m.label for r in body.models if (m := listed.get((r.store, r.key))) and m.used_by]
        if used:
            raise services.ConflictError(f"in use: {', '.join(used)}", "mlx_in_use")
        for ref in body.models:
            await stores[ref.store].delete(ref.key)
    return await _downloaded(session, list(stores.values()))


@router.get("/mlx/settings")
async def get_mlx_settings(session: Session) -> MlxChatConfig:
    """In-app models' answer length limit (tokens; thinking comes on top) and whether an
    answer that repeats itself is stopped."""
    return MlxChatConfig.model_validate(await services.get_setting(session, MLX_CHAT_SETTING) or {})


@router.patch("/mlx/settings")
async def patch_mlx_settings(
    body: MlxChatConfig, session: Session, hub: HubDep, runtime: RuntimeDep
) -> MlxChatConfig:
    """What is not sent stays as it is. Applies from the next turn on (read when each run
    starts); another pool once the model is not being used. Without `qwen4_thoughts` the
    stored ones are deleted."""
    async with services.write_lock(session):
        saved: Any = await services.get_setting(session, MLX_CHAT_SETTING)
        old = MlxChatConfig.model_validate(saved or {})
        new = old.model_copy(update=body.model_dump(exclude_unset=True))
        await services.set_setting(session, hub, MLX_CHAT_SETTING, new.model_dump(), USER)
        if not new.qwen4_thoughts:
            await session.execute(delete(MessageThoughts))
    if new.qwen4_context < old.qwen4_context:
        runtime.memo.clear()  # what was read longer would keep its memory
    runtime.pool, runtime.turbo = new.qwen4_pool, new.qwen4_turbo
    runtime.apply_pool()
    return new


def _mlx_memory(request: Request, runtime: MlxLocalRuntime) -> MlxMemoryOut:
    held = runtime.model_id
    # "<kind>:<folder>" or a chat model's "<folder>#vision": the folder is a catalog key.
    key = Path((held or "").removesuffix(VISION)).name
    entry = next((s.catalog[key] for s in _stores(request) if key in s.catalog), None)
    return MlxMemoryOut(
        model=held and (entry.label if entry else key),
        bytes=runtime.memory(),
        busy=runtime.lock.locked() or runtime.busy(),
    )


@router.get("/mlx/memory")
async def get_mlx_memory(request: Request, runtime: RuntimeDep) -> MlxMemoryOut:
    return _mlx_memory(request, runtime)


@router.post("/mlx/unload")
async def unload_mlx(request: Request, runtime: RuntimeDep) -> MlxMemoryOut:
    """Gives the memory back now; the next use loads the model again."""
    if runtime.lock.locked() or runtime.busy():
        raise services.ConflictError("the in-app model is being used", "mlx_busy")
    runtime.unload()
    return _mlx_memory(request, runtime)


@router.get("/mlx/models")
async def list_mlx_models(session: Session, store: MlxDep) -> MlxModelsOut:
    return await _mlx_out(session, store)


@router.post("/mlx/models/{key}/download")
async def download_mlx_chat_model(key: str, session: Session, store: MlxDep) -> MlxModelsOut:
    """Starts the "모델 받기" job (progress in /activity); already downloaded: nothing."""
    async with store.lock:
        store.download(key)
    return await _mlx_out(session, store)


@router.post("/mlx/models/{key}/extra")
async def download_mlx_extra_file(key: str, session: Session, store: MlxDep) -> MlxModelsOut:
    """Gets the one file a downloaded model lacks (`extra_size`), only when asked to. The
    model can be used meanwhile."""
    async with store.lock:
        store.download(key, only_extra=True)
    return await _mlx_out(session, store)


@router.delete("/mlx/models/{key}")
async def delete_mlx_chat_model(key: str, session: Session, store: MlxDep) -> MlxModelsOut:
    model = store.entry(key)
    async with store.lock:  # checked and removed with nothing put to use in between
        if store.job(key) is not None:
            raise services.ConflictError("the model is still downloading", "mlx_downloading")
        mine = [p for p in await _mlx_providers(session) if p.model_id == model.repo]
        config = await load_config(session)
        if _in_use(model.repo, mine, config, await _bot_models(session)):
            raise services.ConflictError(
                "the model is in use: turn its connection off or pick another router first",
                "mlx_in_use",
            )
        await store.delete(key)
    return await _mlx_out(session, store)


@router.post("/mlx/models/{key}/use")
async def use_mlx_chat_model(
    key: str, session: Session, hub: HubDep, store: MlxDep
) -> MlxModelsOut:
    """One click: the in-app connection (one for all models: made, or turned back on) with
    this chat model as its default; a router model becomes the router instead."""
    model = store.entry(key)
    async with store.lock:
        if (why := store.check()) is not None:
            raise services.ConflictError("MLX cannot run on this computer", why)
        if not store.downloaded(key):
            raise services.ConflictError("download the model first", "mlx_not_downloaded")
        # One that already runs it, else one that chats, else any.
        found = sorted(
            await _mlx_providers(session),
            key=lambda p: (p.model_id != model.repo, store.is_router(p.model_id)),
        )
        changes: dict[str, Any] = {"enabled": True}
        if model.role == "chat" or not found:
            changes["model_id"] = model.repo
        if found:
            provider = found[0]
            if re.match("이 Mac · ", provider.name):  # named after one model before
                changes["name"] = t("이 Mac", "This Mac")
            changes = {k: v for k, v in changes.items() if getattr(provider, k) != v}
            if changes:
                provider = await services.update(
                    session, hub, ModelProvider, provider.id, changes, USER
                )
        else:
            data: dict[str, Any] = {
                "name": t("이 Mac", "This Mac"),
                "kind": "mlx_local",
                "base_url": None,
                "config_json": {},
                "locality": locality("mlx_local", None),
            }
            provider = await services.create(session, hub, ModelProvider, data | changes, USER)
        if model.role == "router":
            config = await load_config(session)
            config.adapter = "tev"
            config.provider_id = provider.id
            config.model_id = model.repo
            await save_config(session, hub, config, USER)
    return await _mlx_out(session, store)


# Budgets ----------------------------------------------------------------------------------


@router.get("/budgets")
async def list_budgets(session: Session, hub: HubDep) -> list[BudgetOut]:
    await budgets.global_policy(session, hub)
    rows = await session.scalars(select(BudgetPolicy).order_by(BudgetPolicy.scope))
    return [BudgetOut.model_validate(r) for r in rows]


@router.patch("/budgets")
async def patch_budget(
    body: BudgetPatch, request: Request, session: Session, hub: HubDep
) -> BudgetOut:
    """Upserts the policy for (scope, scope_id); fields left out keep their value."""
    if (body.scope == "global") != (body.scope_id is None):
        raise services.InvalidError(
            "global has no scope_id; space and bot need one", "budget_scope"
        )
    same_id = (
        BudgetPolicy.scope_id.is_(None)
        if body.scope_id is None
        else BudgetPolicy.scope_id == body.scope_id
    )
    query = select(BudgetPolicy).where(BudgetPolicy.scope == body.scope, same_id)
    changes = body.model_dump(exclude_unset=True, exclude={"scope", "scope_id"})
    policy = await session.scalar(query)
    if policy is None:
        data = {"scope": body.scope, "scope_id": body.scope_id, **changes}
        policy = await services.create(session, hub, BudgetPolicy, data, USER)
    else:
        policy = await services.update(session, hub, BudgetPolicy, policy.id, changes, USER)
    if policy.scope == "global":
        await request.app.state.runner.gate.set_limit(policy.max_concurrent_jobs)
    return BudgetOut.model_validate(policy)


@router.get("/budgets/usage")
async def budget_usage(
    request: Request,
    session: Session,
    hub: HubDep,
    scope: Literal["global", "space", "bot"] = "global",
    scope_id: str | None = None,
) -> BudgetUsage:
    timezone = request.app.state.settings.timezone
    if scope == "global":
        policy: BudgetPolicy | None = await budgets.global_policy(session, hub)
    else:
        policy = await session.scalar(
            select(BudgetPolicy).where(
                BudgetPolicy.scope == scope, BudgetPolicy.scope_id == scope_id
            )
        )
    used = await budgets.usage(session, timezone, scope, scope_id)
    return BudgetUsage(
        scope=scope,
        scope_id=scope_id,
        today_tokens=used.today_tokens,
        month_cost_usd=used.month_cost_usd,
        daily_token_limit=policy.daily_token_limit if policy else None,
        monthly_cost_usd_limit=policy.monthly_cost_usd_limit if policy else None,
    )


# Chat -------------------------------------------------------------------------------------


# The conversation of messages without a thread: every message from before conversations.
DEFAULT_THREAD = "default"


def _in_thread(thread: str) -> ColumnElement[bool]:
    return Message.thread_id == (None if thread == DEFAULT_THREAD else thread)


@router.get("/messages/{message_id}")
async def get_message(message_id: str, session: Session) -> MessageOut:
    """One message, so a link to it can open its conversation."""
    message = await session.get(Message, message_id)
    if message is None:
        raise services.NotFoundError(f"message {message_id} not found")
    return MessageOut.model_validate(message)


@router.get("/spaces/{space_id}/messages")
async def list_messages(
    space_id: str,
    session: Session,
    request: Request,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    thread: str | None = None,
) -> list[MessageOut]:
    """The latest `limit` messages of one conversation (`thread`; left out or "default":
    the one of messages without a thread), oldest first."""
    rows = await session.scalars(
        select(Message)
        .where(Message.space_id == space_id, _in_thread(thread or DEFAULT_THREAD))
        .order_by(Message.created_at.desc())
        .limit(limit)
    )
    messages = list(rows)[::-1]
    tools = request.app.state.runner.registry.tools
    plain = await call_markup.plain_bodies(session, messages, tools)
    return [
        out.model_copy(update={"body": plain.get(out.id, out.body)})
        for out in map(MessageOut.model_validate, messages)
    ]


@router.get("/spaces/{space_id}/threads")
async def list_threads(space_id: str, session: Session) -> list[ThreadOut]:
    """The space's conversations, the one written in last first. Messages without a
    thread are one conversation, "default"."""
    last = (
        select(Message.thread_id, func.max(Message.created_at).label("at"))
        .where(Message.space_id == space_id)
        .group_by(Message.thread_id)
        .subquery()
    )
    rows = await session.execute(
        select(last.c.thread_id, func.substr(Message.body, 1, 200), last.c.at)
        .select_from(last)
        .outerjoin(Message, last.c.thread_id == Message.id)
        .order_by(last.c.at.desc())
    )
    return [
        ThreadOut(
            id=root or DEFAULT_THREAD,
            title=" ".join(body.split())[:60] if root else t("기본 대화", "Main conversation"),
            last_at=at,
        )
        for root, body, at in rows
    ]


_IMAGE_BODY: dict[str, Any] = {
    "requestBody": {
        "required": True,
        "content": {"image/*": {"schema": {"type": "string", "format": "binary"}}},
    }
}


@router.post("/images", status_code=201, openapi_extra=_IMAGE_BODY)
async def upload_image(request: Request) -> ImageOut:
    """A picture to attach to a message (the body is the file). Checked, re-encoded as
    JPEG without its metadata and kept under data_dir/images (images.py)."""
    body = bytearray()
    async for piece in request.stream():
        body += piece
        if len(body) > images.MAX_UPLOAD:
            raise services.InvalidError("the picture is too large", "image_too_large")
    data_dir = request.app.state.settings.data_dir
    return ImageOut(id=await asyncio.to_thread(images.save, data_dir, bytes(body)))


@router.get("/images/{image_id}", response_class=FileResponse)
async def get_image(image_id: str, request: Request) -> FileResponse:
    path = images.path(request.app.state.settings.data_dir, image_id)
    if not path.is_file():
        raise services.NotFoundError("no such image", "no_image")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private"})


async def _picture_reader(
    session: AsyncSession, state: Any, decision: RouteDecision, pinned: bool
) -> None:
    """A turn with pictures goes to an in-app model that reads them: the routed one, else
    (not pinned) an enabled in-app connection's default model or, failing that, another
    downloaded chat model it runs that does. Never a cloud model."""
    chosen = await session.get(ModelProvider, decision.provider_id)
    if chosen is not None and images_for(chosen.kind, decision.model_id, state.mlx):
        return
    if not pinned:
        for provider in await _mlx_providers(session):
            name = _picture_model(provider, state.mlx_models, state.mlx)
            if provider.enabled and name is not None:
                decision.provider_id = provider.id
                decision.provider_name = provider.name
                decision.model_id = name
                decision.locality = provider.locality
                why = t("사진을 읽는 앱 안 모델", "In-app model that reads pictures")
                decision.reason = f"{why} · {decision.reason}"
                return
    raise services.ConflictError("no in-app model that reads pictures", "images_unsupported")


@router.post("/spaces/{space_id}/messages", status_code=201)
async def post_message(
    space_id: str,
    body: MessageIn,
    request: Request,
    session: Session,
    hub: HubDep,
    runner: RunnerDep,
    source_step_id: str | None = None,
) -> PostedOut:
    """`source_step_id`: the artifact that asked for it (its words, not the user's)."""
    sources = await drafts.artifact_sources(session, source_step_id)
    return await start_turn(request, session, hub, runner, space_id, body, sources)


async def fresh_write(
    session: AsyncSession,
    sessionmaker: async_sessionmaker[AsyncSession],
    write: Callable[[AsyncSession], Awaitable[None]],
) -> None:
    """Cleanup after a failed or cancelled request: drops the request's transaction and
    writes on a new session. Run it under asyncio.shield so a cancellation can't stop it."""
    await session.rollback()
    async with sessionmaker() as fresh:
        await write(fresh)


async def start_turn(
    request: Request,
    session: AsyncSession,
    hub: Hub,
    runner: Runner,
    space_id: str,
    body: MessageIn,
    sources: Set[str] = frozenset(),
) -> PostedOut:
    """Routes the message (before saving it, so a refused turn leaves nothing behind),
    saves it and starts the agent run that answers it. Also the command bar's agent turn."""
    return await begin_turn(
        request.app.state, session, hub, runner, space_id, body, sources=sources
    )


async def begin_turn(
    state: Any,
    session: AsyncSession,
    hub: Hub,
    runner: Runner,
    space_id: str,
    body: MessageIn,
    *,
    actor: str = USER,
    force_mode: str | None = None,
    message_id: str | None = None,
    sources: Set[str] = frozenset(),
) -> PostedOut:
    """start_turn without a request (`state` is app.state): automations post as
    `actor`, `force_mode` makes the run stricter ("ask": every write waits for approval),
    `message_id` names the message so a restart can tell whether it was posted, and
    `sources` is where the text came from (privacy.py) when it is not the user's own."""
    space = await session.get(Space, space_id)
    if space is None:
        raise services.NotFoundError(f"space {space_id} not found")
    bot = await session.get(Bot, body.bot_id) if body.bot_id else None
    if body.bot_id and bot is None:
        raise services.NotFoundError(f"bot {body.bot_id} not found")
    pin: TierTarget | None = None
    if body.provider_id:
        pin = TierTarget(provider_id=body.provider_id, model_id=body.model_id)
    elif bot is not None and bot.provider_id:
        pin = TierTarget(provider_id=bot.provider_id, model_id=bot.model)
    if body.thread_id is not None:
        root = await session.get(Message, body.thread_id)
        if root is None or root.space_id != space_id or root.thread_id != root.id:
            raise services.NotFoundError("conversation not found", "no_thread")
    settings = state.settings
    missing = [i for i in body.images if not images.exists(settings.data_dir, i)]
    if missing:
        raise services.NotFoundError("a picture was not uploaded", "no_image")
    came = {space.id, *sources, *privacy.typed(body.body)}
    decision = await route(
        session,
        hub,
        text=body.body,
        space=space,
        bot_id=bot.id if bot else None,
        pin=pin,
        llm_factory=state.llm_factory,
        router_timeout=settings.router_timeout,
        timezone=settings.timezone,
        where=state.locality,
        sessionmaker=state.sessionmaker,
        sources=came,
    )
    if decision.classification is not None and decision.classification.privacy == "sensitive":
        came.add(privacy.LOCAL)
    if body.images:
        await _picture_reader(session, state, decision, pin is not None)
    if body.effort is not None:
        chosen = await session.get(ModelProvider, decision.provider_id)
        if chosen and state.efforts.of(chosen, decision.model_id).take(body.effort):
            decision.effort = body.effort
    data: dict[str, Any] = {"space_id": space.id, "role": "user", "body": body.body}
    data["sources"] = came
    if body.images:
        data["images_json"] = body.images
    data["thread_id"] = body.thread_id
    if body.new_thread:  # a conversation's first message points at itself
        data["id"] = data["thread_id"] = message_id or new_id()
    elif message_id is not None:
        data["id"] = message_id
    message = await services.create(session, hub, Message, data, actor)
    try:
        run = await runner.start(
            session,
            space=space,
            message=message,
            decision=decision,
            bot=bot,
            force_mode=force_mode,
            attended=not actor.startswith("automation:"),
        )
    except BaseException:
        # No run to answer it (an error or a cancelled request): take the message back so
        # a retry doesn't post it twice.
        sessionmaker = state.sessionmaker

        async def take_back(fresh: AsyncSession) -> None:
            await services.delete(fresh, hub, Message, message.id, "system")

        await asyncio.shield(fresh_write(session, sessionmaker, take_back))
        raise
    return PostedOut(message=MessageOut.model_validate(message), run=RunOut.model_validate(run))


# Runs -------------------------------------------------------------------------------------


@router.get("/runs")
async def list_runs(
    session: Session,
    space_id: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    steps: bool = True,
    thread: str | None = None,
) -> list[RunOut]:
    """The latest runs; `thread` keeps those asked in one conversation (with space_id)."""
    query = (
        select(AgentRun)
        .where(AgentRun.kind == "turn")
        .order_by(AgentRun.created_at.desc())
        .limit(limit)
    )
    if space_id is not None:
        query = query.where(AgentRun.space_id == space_id)
    if thread is not None:
        query = query.join(Message, Message.id == AgentRun.message_id).where(_in_thread(thread))
    runs = list(await session.scalars(query))
    found: dict[str, list[StepOut]] = {r.id: [] for r in runs}
    if steps:
        rows = await session.scalars(
            select(AgentRunStep).where(AgentRunStep.run_id.in_(found)).order_by(AgentRunStep.seq)
        )
        for step in rows:
            found[step.run_id].append(StepOut.model_validate(step))
    out: list[RunOut] = []
    for run in runs:
        item = RunOut.model_validate(run)
        item.steps = found[run.id]
        out.append(item)
    return out


@router.post("/runs/{run_id}/cancel", status_code=202)
async def cancel_run(run_id: str, session: Session, runner: RunnerDep) -> RunOut:
    run = await session.get(AgentRun, run_id)
    if run is None:
        raise services.NotFoundError(f"run {run_id} not found")
    if not runner.cancel(run_id):
        raise services.ConflictError("run is not active", "run_inactive")
    return RunOut.model_validate(run)


@router.post("/runs/{run_id}/repeating", status_code=204)
async def choose_for_repeating_run(run_id: str, body: RepeatingIn, runner: RunnerDep) -> None:
    """What to do with an answer that keeps saying the same (status `repeating`)."""
    if not runner.choose(run_id, body.choice):
        raise services.ConflictError("the run is not waiting for a choice", "run_inactive")


# Approvals --------------------------------------------------------------------------------


@router.get("/approvals")
async def list_approvals(
    session: Session,
    status: Literal["pending", "approved", "denied", "expired", "failed"] | None = None,
) -> list[ApprovalOut]:
    query = select(Approval).order_by(Approval.created_at.desc()).limit(200)
    if status is not None:
        query = query.where(Approval.status == status)
    return await today.approvals_out(session, await session.scalars(query))


async def _mark_failed(
    sessionmaker: async_sessionmaker[AsyncSession], hub: Hub, approval_id: str
) -> None:
    """Unless this approval's own delete committed after all (the tool stamps `executed`
    in the delete's transaction): a cut-off await is not a failed delete."""
    async with sessionmaker() as session, services.write_lock(session):
        approval = await session.get(Approval, approval_id, populate_existing=True)
        if approval is None or approval.status != "approved":
            return
        if not approval.payload_json.get("executed"):
            changes = {"status": "failed"}
            await services.update(session, hub, Approval, approval_id, changes, "system")


async def carry_out(
    approval: Approval,
    sessionmaker: async_sessionmaker[AsyncSession],
    hub: Hub,
    registry: ToolRegistry,
    tracked: set[asyncio.Future[None]],
) -> None:
    """Runs an approved MCP call to its end even if the request is cancelled, and marks
    the approval failed only when the call itself did not succeed (target gone, now
    private, a crash): a cancellation after the delete committed leaves it approved."""
    work = asyncio.ensure_future(run_approved(approval, sessionmaker, hub, registry))

    async def settle() -> None:
        try:
            await work
        except BaseException:
            await _mark_failed(sessionmaker, hub, approval.id)

    settling = asyncio.ensure_future(settle())
    tracked.add(settling)  # the app drains these at shutdown (`drain`)
    settling.add_done_callback(tracked.discard)
    try:
        await asyncio.shield(work)
    except BaseException:
        if work.done():  # the call failed: answer only after the approval says so
            await asyncio.shield(settling)
        raise


async def drain(tracked: set[asyncio.Future[None]], grace: float) -> None:
    """Shutdown: lets approved calls finish for `grace` seconds, then cancels the rest
    (their approval turns failed) and waits, all while the engine is still open."""
    if pending := set(tracked):
        _, late = await asyncio.wait(pending, timeout=grace)
        for task in late:
            task.cancel()
        await asyncio.gather(*late, return_exceptions=True)


DECISION = "decision"


def _decision_answer(approval: Approval, body: ApprovalResolve) -> dict[str, Any]:
    if not body.approve:
        return {"choice": None, "note": body.note}
    options: list[str] = approval.payload_json.get("options") or []
    if body.choice is None and not (body.note or "").strip():
        raise services.InvalidError("pick an option or write an answer", "decision_choice")
    if body.choice is not None and body.choice not in options:
        raise services.InvalidError("not one of the options", "decision_choice")
    return {"choice": body.choice, "note": (body.note or "").strip() or None}


async def thread_of(session: AsyncSession, message_id: str | None, space_id: str) -> str | None:
    """The conversation of a message, so a follow-up lands where it was asked."""
    message = await session.get(Message, message_id) if message_id else None
    return message.thread_id if message and message.space_id == space_id else None


async def post_answer(
    state: Any,
    session: AsyncSession,
    hub: Hub,
    runner: Runner,
    space_id: str,
    text: str,
    bot_id: str | None = None,
    thread_id: str | None = None,
    new_thread_id: str | None = None,
    sources: Set[str] = frozenset(),
) -> str | None:
    """The user's answer (to a decision card or a follow-up question) as their message in
    `space_id` (in `thread_id`, or as `new_thread_id`, the first of a new one), starting a
    fresh turn (with `bot_id` if it still exists). If no turn can start (no model, refused),
    the message is still posted. Returns the run's id, if any; nothing when the space is
    gone."""
    if await session.get(Space, space_id) is None:
        return None
    if bot_id and await session.get(Bot, bot_id) is None:
        bot_id = None
    try:
        posted = await begin_turn(
            state,
            session,
            hub,
            runner,
            space_id,
            MessageIn(
                body=text, bot_id=bot_id, thread_id=thread_id, new_thread=new_thread_id is not None
            ),
            message_id=new_thread_id,
            sources=sources,
        )
        return posted.run.id
    except services.KernelError:
        data: dict[str, Any] = {"space_id": space_id, "role": "user", "body": text}
        data |= {"thread_id": thread_id, "sources": sources | privacy.typed(text)}
        if new_thread_id is not None:
            data["id"] = data["thread_id"] = new_thread_id
        await services.create(session, hub, Message, data, USER)
        return None


def _decision_text(payload: dict[str, Any]) -> str:
    lines = [f"[{t('결정', 'Decision')}] {payload.get('question', '')}"]
    if payload.get("choice"):
        lines.append(f"{t('선택', 'Choice')}: {payload['choice']}")
    if payload.get("note"):
        lines.append(f"{t('메모', 'Note')}: {payload['note']}")
    return "\n".join(lines)


async def _follow_up(
    state: Any, session: AsyncSession, hub: Hub, runner: Runner, approval: Approval
) -> None:
    """After a decision is resolved (once: a second click got 409 before this): the
    choice goes into the space it was asked in as the user's message, starting a fresh
    turn that reads the conversation (the draft included) and the choice. Nothing the
    asking run did is run again. If no turn can start (no model, refused), the message
    is still posted. A linked task waits on the bot while that turn runs, else on no one."""
    payload = approval.payload_json
    space_id: str | None = payload.get("space_id")
    run_id: str | None = None
    if approval.status == "approved" and space_id:
        text = _decision_text(payload)
        asking = await session.get(AgentRun, approval.run_id) if approval.run_id else None
        thread = await thread_of(session, asking.message_id if asking else None, space_id)
        run_id = await post_answer(
            state,
            session,
            hub,
            runner,
            space_id,
            text,
            payload.get("bot_id"),
            thread,
            sources=privacy.of(approval),
        )
    task_id: str | None = payload.get("task_id")
    if task_id is not None:
        await wait_on_run(session, hub, task_id, run_id)


async def wait_on_run(session: AsyncSession, hub: Hub, task_id: str, run_id: str | None) -> None:
    """The task points at the turn now working on it and shows "봇 작업 중" while that
    turn still runs (checked under the write lock: a turn that already ended leaves it
    waiting on no one, as settle_tasks would)."""
    async with services.write_lock(session):
        task = await session.get(Task, task_id, populate_existing=True)
        if task is None:
            return
        run = await session.get(AgentRun, run_id, populate_existing=True) if run_id else None
        working = run is not None and run.status in ACTIVE
        changes: dict[str, Any] = {"waiting_on": "bot" if working else "none"}
        if run_id:
            changes["run_id"] = run_id
        await services.update(session, hub, Task, task_id, changes, USER)


@router.post("/approvals/{approval_id}/resolve")
async def resolve_approval(
    approval_id: str,
    body: ApprovalResolve,
    request: Request,
    session: Session,
    hub: HubDep,
    runner: RunnerDep,
) -> ApprovalOut:
    status = "approved" if body.approve else "denied"
    found = await session.get(Approval, approval_id)
    answer = _decision_answer(found, body) if found and found.action == DECISION else None
    approval = await services.resolve_approval(session, hub, approval_id, status, USER, answer)
    runner.waits.notify(approval_id, status)
    if approval.action == DECISION:
        await _follow_up(request.app.state, session, hub, runner, approval)
    if approval.action == MCP_ACTION and status == "approved":
        # An MCP agent's destructive call runs now, as that agent, under the same guards.
        sessionmaker = request.app.state.sessionmaker
        tracked = request.app.state.approval_work
        await carry_out(approval, sessionmaker, hub, runner.registry, tracked)
    return (await today.approvals_out(session, [approval]))[0]


# Artifacts (render_artifact mini apps) -----------------------------------------------------


async def _artifact_space(session: AsyncSession, step_id: str) -> str:
    step = await session.get(AgentRunStep, step_id)
    if step is None or step.kind != "tool_call" or step.tool_name != "render_artifact":
        raise services.NotFoundError(f"artifact {step_id} not found")
    run = await session.get(AgentRun, step.run_id)
    if run is None or run.space_id is None:
        raise services.NotFoundError(f"artifact {step_id} has no space")
    return run.space_id


@router.get("/artifacts/{step_id}/state")
async def get_artifact_state(step_id: str, session: Session) -> ArtifactStateOut:
    await _artifact_space(session, step_id)
    row = await session.get(ArtifactState, step_id)
    if row is None:
        return ArtifactStateOut(id=step_id)
    return ArtifactStateOut(id=step_id, state=row.state_json, updated_at=row.updated_at)


@router.put("/artifacts/{step_id}/state")
async def put_artifact_state(
    step_id: str, body: ArtifactStateIn, session: Session, hub: HubDep
) -> ArtifactStateOut:
    """Saves a mini app's state (through services: in event_log, live on other screens)."""
    if len(json.dumps(body.state)) > MAX_ARTIFACT_STATE:
        raise services.InvalidError("artifact state is too large", "artifact_state_size")
    async with services.write_lock(session):
        space_id = await _artifact_space(session, step_id)
        step = await session.get(AgentRunStep, step_id)  # loaded under this lock just now
        if step is None or step.args_json is None:  # scrubbed: its OS context was cleared
            raise services.ConflictError("the artifact was cleared", "artifact_cleared")
        row = await session.get(ArtifactState, step_id, populate_existing=True)
        current = row.updated_at if row else None
        if current != body.expected_updated_at:
            raise services.ConflictError("the state changed elsewhere", "state_conflict")
        if row is None:
            data = {"id": step_id, "space_id": space_id, "state_json": body.state}
            row = await services.create(session, hub, ArtifactState, data, USER)
        else:
            changes = {"state_json": body.state}
            row = await services.update(session, hub, ArtifactState, step_id, changes, USER)
    return ArtifactStateOut(id=step_id, state=row.state_json, updated_at=row.updated_at)
