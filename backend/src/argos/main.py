import asyncio
import math
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from argos import (
    __version__,
    api,
    api_agents,
    api_browser,
    api_integrations,
    api_knowledge,
    api_os,
    api_perception,
    api_setup,
    api_voice,
    budgets,
    legacy,
    services,
    ws,
)
from argos.agent_browser import AgentBrowser
from argos.ant_login import AntLogin
from argos.automation import Automations, actor_for
from argos.backup import Backups
from argos.caldav_sync import CalDAVConnector
from argos.config import Settings, settings
from argos.connectors import Connectors
from argos.db import make_engine, make_sessionmaker
from argos.dreaming import Dreamer
from argos.efforts import Efforts
from argos.follow_ups import FollowUps
from argos.github_sync import GitHubConnector
from argos.i18n import t
from argos.keychain import KeyringStore, MemoryStore, SecretStore
from argos.knowledge import Knowledge, make_embedder_factory
from argos.lms_canvas import CanvasConnector
from argos.mcp_server import build_mcp
from argos.mlx_embed import MlxEmbeddings
from argos.mlx_models import MlxChatModels, ModelsLocation, adopt_v03
from argos.mlx_voice import MlxVoiceModels
from argos.models import AutomationRule
from argos.perception import MacReader
from argos.providers import LocalityProbe, make_llm_factory
from argos.push import MacNotifier, Notifier, PushSender
from argos.runner import Runner
from argos.runtime import (
    MLX_CHAT_SETTING,
    MlxLocalRuntime,
    memory_pressure,
    subprocess_runner,
)
from argos.schemas import JobOut, MessageIn, MlxChatConfig
from argos.supervisor import Job, JobSupervisor, restarting
from argos.ws import Hub


def create_app(config: Settings | None = None) -> FastAPI:
    config = config or settings

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        config.db_file.parent.mkdir(parents=True, exist_ok=True)
        engine = make_engine(config.db_url)  # refuses a v0.3 database, read-only
        hub = Hub()

        def job_changed(job: Job) -> None:
            hub.publish(
                {"type": "job.updated", "job": JobOut.model_validate(job).model_dump(mode="json")}
            )

        supervisor = JobSupervisor(on_change=job_changed)
        sessionmaker = make_sessionmaker(engine)
        secrets: SecretStore = (
            MemoryStore() if config.secret_backend == "memory" else KeyringStore()
        )
        mlx = MlxLocalRuntime()
        llm_factory = make_llm_factory(secrets, mlx)
        app.state.settings = config
        app.state.cli_runner = subprocess_runner
        app.state.sessionmaker = sessionmaker
        app.state.hub = hub
        app.state.supervisor = supervisor
        app.state.secrets = secrets
        app.state.legacy_keys = (
            legacy.NoLegacyKeys()
            if config.secret_backend == "memory"
            else legacy.KeyringLegacyKeys()
        )
        app.state.mlx = mlx
        # Tests swap these for fakes; the runner reads app.state.llm_factory at each run.
        app.state.llm_factory = llm_factory
        # Live model locality (and Ollama's native API); tests give it a fake transport.
        locality = LocalityProbe()
        app.state.locality = locality
        app.state.efforts = Efforts(mlx, locality)
        # Tests swap app.state.embedder_factory (fake embeddings) and knowledge.parser.
        app.state.embedder_factory = make_embedder_factory(secrets)
        # Where every in-app model lives (Settings can move it); v0.3 chat models first
        # move into this version's folder.
        adopt_v03(config.data_dir / "models")
        location = ModelsLocation(config.data_dir)
        app.state.models_location = location
        # In-app MLX embedding models; tests swap its check/make and give it a transport.
        app.state.mlx_embeddings = MlxEmbeddings(config, supervisor, mlx, location=location)
        # In-app MLX chat and router models; a downloaded catalog repo runs from its folder.
        app.state.mlx_models = MlxChatModels(config, supervisor, mlx, location=location)
        mlx.resolve = app.state.mlx_models.resolve
        mlx.sampling = app.state.mlx_models.sampling_for
        mlx.thinks = app.state.mlx_models.thinks
        # In-app MLX speech models; tests swap its check/loader and give it a transport.
        app.state.mlx_voice = MlxVoiceModels(config, supervisor, mlx, location=location)
        knowledge = Knowledge(
            sessionmaker,
            hub,
            supervisor,
            config,
            lambda p, m: app.state.embedder_factory(p, m),
            locality,
            mlx_embedder=lambda key: app.state.mlx_embeddings.embedder(key),
        )
        app.state.knowledge = knowledge
        browser = AgentBrowser(config.data_dir, supervisor)
        app.state.browser = browser
        app.state.ant = AntLogin()
        runner = Runner(
            sessionmaker,
            hub,
            supervisor,
            config,
            lambda p, m: app.state.llm_factory(p, m),
            where=locality,
            embed_query=knowledge.embed_query,
            browser=browser,
            efforts=app.state.efforts,
        )
        app.state.runner = runner
        dreamer = Dreamer(
            sessionmaker,
            hub,
            supervisor,
            config,
            lambda p, m: app.state.llm_factory(p, m),
            locality,
        )
        app.state.dreamer = dreamer
        # External connectors; tests swap a module's server/client factory for a fake.
        connectors = Connectors(
            sessionmaker,
            hub,
            supervisor,
            config,
            secrets,
            [CalDAVConnector(), CanvasConnector(), GitHubConnector()],
        )
        app.state.connectors = connectors
        # Reads the clipboard/front window only when the user asks; tests swap in a fake.
        app.state.perception_reader = MacReader()

        async def start_automation(
            session: AsyncSession,
            rule: AutomationRule,
            body: str,
            message_id: str,
            sources: set[str],
        ) -> tuple[str, str]:
            # Each rule has one conversation: its next turn goes where its last one went.
            last = await automations.last_message(session, rule.id, message_id)
            thread = await api_agents.thread_of(session, last, rule.space_id)
            posted = await api_agents.begin_turn(
                app.state,
                session,
                hub,
                runner,
                rule.space_id,
                MessageIn(
                    body=body, bot_id=rule.bot_id, thread_id=thread, new_thread=thread is None
                ),
                actor=actor_for(rule.id),
                force_mode="ask" if rule.require_approval else None,
                message_id=message_id,
                sources=sources,
            )
            return posted.message.id, posted.run.id

        automations = Automations(sessionmaker, hub, config, start_automation)
        app.state.automations = automations
        # Tests swap push.transport (httpx MockTransport) and mac.run.
        notifier = Notifier(sessionmaker, hub, config, PushSender(secrets, config), MacNotifier())
        app.state.notifier = notifier
        connectors.notify = notifier.send
        follow_up_timer = FollowUps(sessionmaker, hub, config, notifier.send)
        app.state.follow_ups = follow_up_timer
        backups = Backups(sessionmaker, supervisor, config)
        app.state.backups = backups
        approval_work: set[asyncio.Future[None]] = set()  # approved MCP calls running
        app.state.approval_work = approval_work

        async def idle_seconds() -> float:
            async with sessionmaker() as session:
                minutes = (await budgets.global_policy(session, hub)).idle_unload_minutes
            minutes = 5.0 if minutes is None else minutes
            return math.inf if minutes < 0 else 60.0 * minutes

        def in_app_work() -> bool:
            """Work that needs the model again: a turn, also one waiting for an approval,
            and an indexing pass between two batches."""
            return runner.uses_mlx() or bool(supervisor.list("running", "indexing"))

        mlx.busy = in_app_work

        async def mlx_chat_config() -> MlxChatConfig:
            async with sessionmaker() as session:
                saved: Any = await services.get_setting(session, MLX_CHAT_SETTING)
            return MlxChatConfig.model_validate(saved or {})

        async def advise_smaller_pool() -> bool:
            """Once per start, on the screens that are open; never after the user closed it."""
            if (await mlx_chat_config()).pool_notice_closed:
                return True
            hub.publish({"type": "mlx.memory_short"})
            return hub.clients > 0

        mlx.pressure = memory_pressure
        mlx.short_of_memory = advise_smaller_pool

        try:
            async with sessionmaker() as session:
                # First: the jobs and rows made below carry names in it.
                await api.load_language(session, config.data_dir)
                await services.seed_defaults(session, hub)
                policy = await budgets.global_policy(session, hub)
            chosen = await mlx_chat_config()
            mlx.pool, mlx.turbo = chosen.qwen4_pool, chosen.qwen4_turbo
            await runner.gate.set_limit(policy.max_concurrent_jobs)
            await runner.recover()
            supervisor.start(
                "MLX idle unload",
                restarting(lambda: mlx.idle_loop(config.idle_check_interval, idle_seconds)),
                kind="timer",
            )
            supervisor.start(
                lambda: t("제안 주기 확인", "Suggestion schedule"),
                restarting(dreamer.loop),
                kind="timer",
            )
            supervisor.start(
                lambda: t("지식 감시", "Knowledge watch"), restarting(knowledge.loop), kind="timer"
            )
            await connectors.recover()
            # Cursors first: a request answered after startup always writes past them.
            await automations.seed()
            await notifier.seed()
            supervisor.start(
                lambda: t("커넥터 주기 확인", "Connector schedule"),
                restarting(connectors.loop),
                kind="timer",
            )
            supervisor.start(
                lambda: t("자동화", "Automations"), restarting(automations.loop), kind="timer"
            )
            supervisor.start(
                lambda: t("알림", "Notifications"), restarting(notifier.loop), kind="timer"
            )
            supervisor.start(
                lambda: t("후속 질문", "Follow-ups"), restarting(follow_up_timer.loop), kind="timer"
            )
            supervisor.start(
                lambda: t("DB 백업 주기 확인", "Database backup schedule"),
                restarting(backups.loop),
                kind="timer",
            )
            supervisor.start(
                lambda: t("브라우저 유휴 확인", "Idle browser check"),
                restarting(browser.idle_loop),
                kind="timer",
            )
            async with mcp.session_manager.run():
                yield
        finally:
            # Background work first: it may still write through the engine.
            await api_agents.drain(approval_work, config.shutdown_grace)
            await supervisor.stop(config.shutdown_grace)
            await app.state.browser.close()
            hub.close()
            await engine.dispose()

    app = FastAPI(title="Argos", version=__version__, lifespan=lifespan)
    app.include_router(api.router)
    app.include_router(api_agents.router)
    app.include_router(api_os.router)
    app.include_router(api_knowledge.router)
    app.include_router(api_integrations.router)
    app.include_router(api_perception.router)
    app.include_router(api_voice.router)
    app.include_router(api_setup.router)
    app.include_router(api_browser.router)
    app.include_router(ws.router)
    # MCP over Streamable HTTP at /mcp (stateless JSON; DNS-rebinding protection on).
    mcp = build_mcp(app)
    app.router.routes.extend(
        mcp.streamable_http_app(
            streamable_http_path="/mcp", stateless_http=True, json_response=True, host=config.host
        ).routes
    )

    if config.static_dir is not None:
        serve_frontend(app, config.static_dir)

    @app.exception_handler(services.KernelError)
    async def kernel_error(_request: Request, exc: services.KernelError) -> JSONResponse:
        # `code` is stable; the UI words its own message from it.
        return JSONResponse({"detail": str(exc), "code": exc.code}, status_code=exc.status)

    return app


def serve_frontend(app: FastAPI, root: Path) -> None:
    """The built frontend on the API's own port (the desktop app). Unknown paths get
    index.html so client-side routes (/s/…, /settings) load on refresh. Registered after
    the API and MCP routes, so those always win."""
    root = root.resolve()
    index = root / "index.html"

    @app.api_route("/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    async def frontend(path: str) -> Response:  # pyright: ignore[reportUnusedFunction]
        if path.split("/", 1)[0] in ("api", "ws", "mcp"):
            raise HTTPException(404)
        file = (root / path).resolve()
        if path and file.is_file() and file.is_relative_to(root):
            # Built assets carry a content hash in their names; the page itself must not stick.
            hashed = path.startswith("assets/")
            cache = "public, max-age=31536000, immutable" if hashed else "no-cache"
            return FileResponse(file, headers={"Cache-Control": cache})
        return FileResponse(index, headers={"Cache-Control": "no-cache"})


app = create_app()
