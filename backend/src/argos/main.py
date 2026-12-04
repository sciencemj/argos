import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, Response

from argos import (
    argos_tools,
    caldav_sync,
    dreaming,
    lms,
    lms_canvas,
    lms_digest,
    lms_extension,
    local_mlx,
    notify,
    onboarding,
    ops,
    providers,
    remote,
    services,
    usage,
    vault,
)
from argos.api import (
    install_error_handlers,
    router,
    settle_classifier_kind,
    settle_classifier_kind_later,
    ws_router,
)
from argos.classifier import apply_overrides, build_classifier
from argos.config import Settings, settings
from argos.db import make_engine, make_sessionmaker
from argos.extra_tools import register_extra_tools
from argos.file_tools import register_file_tools
from argos.harness import core_tools
from argos.hub import hub
from argos.lms import router as lms_router
from argos.mcp_server import build_mcp
from argos.plugins import load_plugins
from argos.private import router as private_router
from argos.runner import Runner
from argos.summarizer import LmsSummaries, build_summarizer, build_text_model


def create_app(
    config: Settings = settings, provider_keychain: providers.KeyStore | None = None
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        config.db_path.parent.mkdir(parents=True, exist_ok=True)
        config.argos_workspace.mkdir(parents=True, exist_ok=True)  # native harness files
        await asyncio.to_thread(lms_extension.refresh, config.data_dir)
        engine = make_engine(config.db_url)
        app.state.sessionmaker = make_sessionmaker(engine)
        async with app.state.sessionmaker() as session:
            seed = await asyncio.to_thread(services.load_seed, config.seed_path)
            await services.seed_defaults(session, seed)
            app.state.provider_keychain = provider_keychain or providers.Keychain()
            await providers.ensure_default_provider(session, config, app.state.provider_keychain)
            loaded = await providers.load_providers(session, app.state.provider_keychain)
            overrides = await services.get_settings_overrides(session)
        app.state.base_settings = providers.with_providers(config, loaded)
        app.state.settings = apply_overrides(app.state.base_settings, overrides)
        # In-app MLX models (local_mlx.py): one runtime and its downloads, used only when
        # the classifier is set to "mlx"; nothing loads until the first request.
        app.state.mlx = local_mlx.MlxRuntime(lambda: app.state.settings)
        local_mlx.set_runtime(app.state.mlx)  # for chat on "이 Mac (MLX)"
        app.state.mlx_downloads = local_mlx.MlxDownloads(lambda: app.state.settings, app.state.mlx)
        app.state.classifier = build_classifier(app.state.settings, app.state.mlx)
        app.state.summarizer = build_summarizer(app.state.settings, app.state.mlx)
        app.state.runner = Runner(app.state.sessionmaker, app.state.settings)
        app.state.runner.classifier = lambda: app.state.classifier
        # A classifier from .env or saved before Argos recorded whether its model is a
        # decision model: find out (summaries stay off until then).
        app.state.settings_lock = asyncio.Lock()  # api.settings_lock
        app.state.classifier_kind = None
        if not await settle_classifier_kind(app.state):
            app.state.classifier_kind = asyncio.create_task(settle_classifier_kind_later(app.state))
        # Native harness tools (v0.2): Argos tools, workspace files/shell, then plugins.
        argos_tools.register_argos_tools(core_tools)
        register_file_tools(core_tools)
        register_extra_tools(core_tools)
        app.state.plugins = await asyncio.to_thread(
            load_plugins, config.data_dir / "plugins", core_tools
        )
        async with app.state.sessionmaker() as session:
            await services.abandon_running_runs(session)
            await services.abandon_run_approvals(session)
            await services.sweep_attachments(session, config.attachments_dir, datetime.now(UTC))
        app.state.calendar_sync = caldav_sync.CalendarSync(
            app.state.sessionmaker,
            lambda: app.state.settings,
            caldav_sync.Keychain(),
            classifier=lambda: app.state.classifier,
        )
        if config.caldav_poll_minutes > 0:
            app.state.calendar_sync.start()

        app.state.notifier = notify.Notifier(
            app.state.sessionmaker, lambda: app.state.settings, runner=app.state.runner
        )
        app.state.notifier.start()
        app.state.lms_summaries = LmsSummaries(
            app.state.sessionmaker, lambda: app.state.summarizer, lambda: app.state.settings
        )
        await app.state.lms_summaries.start()
        app.state.lms_digests = lms_digest.LmsDigests(
            app.state.sessionmaker,
            lambda: build_text_model(app.state.settings, app.state.mlx),
            lambda: app.state.settings,
            lambda: datetime.now(UTC),
        )
        app.state.dreamer = dreaming.Dreamer(
            app.state.sessionmaker,
            lambda s: build_text_model(s, app.state.mlx),
            lambda: app.state.settings,
            lambda: datetime.now(UTC),
        )
        app.state.dreamer.start()  # checks the interval itself (0 = off)
        app.state.lms_sync = lms_canvas.LmsSync(
            app.state.sessionmaker,
            lambda: app.state.settings,
            lambda: app.state.lms_summaries,
            lms_canvas.Keychain(),
            lms.sync_lock,
        )
        if config.lms_poll_minutes > 0:
            app.state.lms_sync.start()
        # Materials downloaded before the knowledge index existed (or by the extension).
        app.state.knowledge_index = asyncio.create_task(app.state.lms_sync.index_materials())
        app.state.backups = ops.Backups(lambda: app.state.settings)
        if config.auto_backup:
            app.state.backups.start()
        app.state.usage = usage.UsageMonitor(lambda: app.state.settings)
        app.state.runner.usage = app.state.usage
        app.state.usage.start()
        app.state.vault_sync = vault.VaultSync(app.state.sessionmaker, lambda: app.state.settings)
        app.state.vault_sync.watch()
        app.state.vault_sync.nudge()  # index and tasks once at start

        def on_change(_type: str, data: dict[str, Any]) -> None:
            kind = data.get("object_type")
            # Push Argos-side edits right away: events, deadlines, and the channel or
            # area that decides a deadline's calendar (Phase 18).
            if kind in ("event", "task", "channel", "area"):
                app.state.calendar_sync.nudge()
            if kind == "task":  # a linked task may need its checkbox ticked
                app.state.vault_sync.nudge()
            if _type == "agent.done":  # a run used up some of the plan: look again soon
                app.state.usage.refresh_soon()
            # A new or corrected LMS notice or assignment: the course digest may be out
            # of date.
            app.state.lms_digests.on_change(_type, data)

        if config.desktop_app is not None:
            # After an update: refresh the skill copies and MCP addresses Argos installed.
            app.state.tool_refresh = asyncio.create_task(
                asyncio.to_thread(onboarding.refresh, app.state.settings)
            )

        if app.state.settings.remote_autostart:
            # "Open on the phone when the app starts": put the serve path back (in the
            # background: the Tailscale CLI can be slow or waiting for a login).
            app.state.remote_start = asyncio.create_task(
                asyncio.to_thread(remote.Tailscale(app.state.settings).serve_on)
            )

        stop_listening = hub.listen(on_change)
        async with mcp.session_manager.run():
            yield
        stop_listening()
        if app.state.classifier_kind is not None:
            app.state.classifier_kind.cancel()
            await asyncio.gather(app.state.classifier_kind, return_exceptions=True)
        app.state.knowledge_index.cancel()
        await asyncio.gather(app.state.knowledge_index, return_exceptions=True)
        if starting := getattr(app.state, "remote_start", None):
            await asyncio.wait([starting], timeout=5)
            starting.cancel()  # still waiting on Tailscale: give up (no DB involved)
            await asyncio.gather(starting, return_exceptions=True)
        if refreshing := getattr(app.state, "tool_refresh", None):
            refreshing.cancel()  # the CLI thread finishes on its own; it uses no DB
            await asyncio.gather(refreshing, return_exceptions=True)
        await app.state.vault_sync.stop()
        await app.state.usage.stop()
        await app.state.notifier.stop()
        await app.state.lms_sync.stop()
        await app.state.lms_summaries.stop()
        await app.state.lms_digests.stop()
        await app.state.dreamer.stop()
        await app.state.mlx_downloads.stop()
        await app.state.backups.stop()
        await app.state.calendar_sync.stop()
        await app.state.runner.shutdown()
        await argos_tools.stop()  # background inbox classification from tool calls
        await app.state.mlx.stop()  # after everything that may still ask the model
        if local_mlx.runtime() is app.state.mlx:
            local_mlx.set_runtime(None)
        await engine.dispose()

    app = FastAPI(title="Argos", lifespan=lifespan)
    app.include_router(router)
    app.include_router(lms_router)
    app.include_router(private_router)
    app.include_router(ws_router)
    # MCP over Streamable HTTP at /mcp (a single route; DNS-rebinding protection on).
    mcp = build_mcp(app)
    app.state.mcp = mcp  # the agent form lists its tools
    app.router.routes.extend(
        mcp.streamable_http_app(streamable_http_path="/mcp", host=config.host).routes
    )
    install_error_handlers(app)
    app.add_middleware(remote.RemoteGate)  # Phase 14: requests through Tailscale serve
    if config.static_dir is not None:
        serve_frontend(app, config.static_dir)
    return app


def serve_frontend(app: FastAPI, root: Path) -> None:
    """The built frontend on the API's own port (desktop app, PLAN Phase 12). Unknown
    paths get index.html so client-side routes (/c/…, /settings) load on refresh."""
    root = root.resolve()
    index = root / "index.html"

    @app.api_route("/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    async def frontend(request: Request, path: str) -> Response:  # pyright: ignore[reportUnusedFunction]
        if path.split("/", 1)[0] in ("api", "ws", "mcp"):
            raise HTTPException(404)
        file = (root / path).resolve()
        if path and file.is_file() and file.is_relative_to(root):
            # Built assets carry a content hash in their names; the page itself must not stick.
            hashed = path.startswith("assets/")
            cache = "public, max-age=31536000, immutable" if hashed else "no-cache"
            return FileResponse(file, headers={"Cache-Control": cache})
        base: str | None = request.scope.get("state", {}).get("remote_base")
        if base:  # opened through Tailscale serve under the remote path
            html = remote.rewrite_index(index.read_text(encoding="utf-8"), base)
            return HTMLResponse(html, headers={"Cache-Control": "no-cache"})
        return FileResponse(index, headers={"Cache-Control": "no-cache"})


app = create_app()
