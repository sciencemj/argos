import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from argos import __version__, api, api_agents, api_knowledge, api_os, budgets, services, ws
from argos.config import Settings, settings
from argos.db import make_engine, make_sessionmaker
from argos.dreaming import Dreamer
from argos.keychain import KeyringStore, MemoryStore, SecretStore
from argos.knowledge import Knowledge, make_embedder_factory
from argos.mcp_server import build_mcp
from argos.mlx_embed import MlxEmbeddings
from argos.providers import LocalityProbe, make_llm_factory
from argos.runner import Runner
from argos.runtime import MlxLocalRuntime
from argos.schemas import JobOut
from argos.supervisor import Job, JobSupervisor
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
        app.state.sessionmaker = sessionmaker
        app.state.hub = hub
        app.state.supervisor = supervisor
        app.state.secrets = secrets
        app.state.mlx = mlx
        # Tests swap these for fakes; the runner reads app.state.llm_factory at each run.
        app.state.llm_factory = llm_factory
        # Live model locality (and Ollama's native API); tests give it a fake transport.
        locality = LocalityProbe()
        app.state.locality = locality
        # Tests swap app.state.embedder_factory (fake embeddings) and knowledge.parser.
        app.state.embedder_factory = make_embedder_factory(secrets)
        # In-app MLX embedding models; tests swap its check/make and give it a transport.
        app.state.mlx_embeddings = MlxEmbeddings(config, supervisor, mlx)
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
        runner = Runner(
            sessionmaker,
            hub,
            supervisor,
            config,
            lambda p, m: app.state.llm_factory(p, m),
            where=locality,
            embed_query=knowledge.embed_query,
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
        approval_work: set[asyncio.Future[None]] = set()  # approved MCP calls running
        app.state.approval_work = approval_work

        async def idle_seconds() -> float:
            async with sessionmaker() as session:
                minutes = (await budgets.global_policy(session, hub)).idle_unload_minutes
            return 60.0 * (1.0 if minutes is None else minutes)

        try:
            async with sessionmaker() as session:
                await services.seed_defaults(session, hub)
                policy = await budgets.global_policy(session, hub)
            await runner.gate.set_limit(policy.max_concurrent_jobs)
            await runner.recover()
            supervisor.start(
                "MLX idle unload",
                mlx.idle_loop(config.idle_check_interval, idle_seconds),
                kind="timer",
            )
            supervisor.start("제안 주기 확인", dreamer.loop(), kind="timer")
            supervisor.start("지식 감시", knowledge.loop(), kind="timer")
            async with mcp.session_manager.run():
                yield
        finally:
            # Background work first: it may still write through the engine.
            await api_agents.drain(approval_work, config.shutdown_grace)
            await supervisor.stop(config.shutdown_grace)
            hub.close()
            await engine.dispose()

    app = FastAPI(title="Argos", version=__version__, lifespan=lifespan)
    app.include_router(api.router)
    app.include_router(api_agents.router)
    app.include_router(api_os.router)
    app.include_router(api_knowledge.router)
    app.include_router(ws.router)
    # MCP over Streamable HTTP at /mcp (stateless JSON; DNS-rebinding protection on).
    mcp = build_mcp(app)
    app.router.routes.extend(
        mcp.streamable_http_app(
            streamable_http_path="/mcp", stateless_http=True, json_response=True, host=config.host
        ).routes
    )

    @app.exception_handler(services.KernelError)
    async def kernel_error(_request: Request, exc: services.KernelError) -> JSONResponse:
        # `code` is stable; the UI words its own message from it.
        return JSONResponse({"detail": str(exc), "code": exc.code}, status_code=exc.status)

    return app


app = create_app()
