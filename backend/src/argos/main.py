from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from argos import __version__, api, services, ws
from argos.config import Settings, settings
from argos.db import make_engine, make_sessionmaker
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
        app.state.settings = config
        app.state.sessionmaker = make_sessionmaker(engine)
        app.state.hub = hub
        app.state.supervisor = supervisor
        try:
            async with app.state.sessionmaker() as session:
                await services.seed_defaults(session, hub)
            yield
        finally:
            # Background work first: it may still write through the engine.
            await supervisor.stop(config.shutdown_grace)
            hub.close()
            await engine.dispose()

    app = FastAPI(title="Argos", version=__version__, lifespan=lifespan)
    app.include_router(api.router)
    app.include_router(ws.router)

    @app.exception_handler(services.KernelError)
    async def kernel_error(_request: Request, exc: services.KernelError) -> JSONResponse:
        # `code` is stable; the UI words its own message from it.
        return JSONResponse({"detail": str(exc), "code": exc.code}, status_code=exc.status)

    return app


app = create_app()
