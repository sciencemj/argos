import asyncio

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from argos.config import Settings
from argos.db import make_engine, make_sessionmaker
from argos.main import create_app
from argos.models import AppSetting
from argos.supervisor import Job, JobSupervisor


async def test_job_lifecycle() -> None:
    changes: list[tuple[str, str]] = []
    supervisor = JobSupervisor(on_change=lambda j: changes.append((j.name, j.status)))

    async def boom() -> None:
        raise ValueError("bad")

    ok = supervisor.start("ok", asyncio.sleep(0))
    bad = supervisor.start("bad", boom())
    await asyncio.wait([ok.task, bad.task])
    await asyncio.sleep(0)  # done callbacks run on the next loop turn
    assert (ok.status, bad.status) == ("done", "failed")
    assert bad.error == "ValueError: bad"
    assert ("ok", "running") in changes and ("ok", "done") in changes
    assert [j.name for j in supervisor.list()] == ["bad", "ok"]


async def test_cancel() -> None:
    supervisor = JobSupervisor()
    job = supervisor.start("sleep", asyncio.sleep(60))
    assert supervisor.cancel(job.id)
    await asyncio.wait([job.task])
    await asyncio.sleep(0)
    assert job.status == "cancelled" and job.finished_at is not None
    assert not supervisor.cancel(job.id)
    assert not supervisor.cancel("unknown")


async def test_shutdown_cancels_and_awaits_every_job() -> None:
    supervisor = JobSupervisor()
    cleaned: list[str] = []

    async def worker(name: str) -> None:
        try:
            await asyncio.sleep(60)
        finally:
            await asyncio.sleep(0.01)  # cleanup that itself awaits
            cleaned.append(name)

    jobs = [supervisor.start(n, worker(n)) for n in ("a", "b")]
    await asyncio.sleep(0)
    await supervisor.stop(grace=5)
    assert sorted(cleaned) == ["a", "b"]
    assert all(j.task.done() for j in jobs)
    with pytest.raises(RuntimeError):
        supervisor.start("late", asyncio.sleep(0))


async def test_history_is_bounded() -> None:
    supervisor = JobSupervisor(history=2)
    for i in range(4):
        job = supervisor.start(str(i), asyncio.sleep(0))
        await asyncio.wait([job.task])
        await asyncio.sleep(0)
    assert [j.name for j in supervisor.list()] == ["3", "2"]


def test_the_timers_names_follow_the_language(client: TestClient) -> None:
    def names() -> set[str]:
        return {j["name"] for j in client.get("/api/v1/jobs", params={"kind": "timer"}).json()}

    assert "지식 감시" in names()
    client.put("/api/v1/settings/language", json={"language": "en"})
    assert "Knowledge watch" in names() and "지식 감시" not in names()


def test_app_shutdown_awaits_jobs_before_disposing_the_engine(settings: Settings) -> None:
    """A job's cleanup can still write to the database while the app stops."""
    app = create_app(settings)
    with TestClient(app) as client:
        supervisor: JobSupervisor = app.state.supervisor
        sessionmaker = app.state.sessionmaker

        async def worker() -> None:
            try:
                await asyncio.sleep(60)
            finally:
                async with sessionmaker() as session:
                    session.add(AppSetting(key="cleanup", value_json=True))
                    await session.commit()

        job: Job = client.portal.call(lambda: _start(supervisor, worker()))  # type: ignore[union-attr]
        listed = client.get("/api/v1/jobs").json()
        assert (job.id, "running") in [(j["id"], j["status"]) for j in listed]

    assert job.status == "cancelled"

    async def read() -> object:
        engine = make_engine(settings.db_url)
        async with make_sessionmaker(engine)() as session:
            value = await session.scalar(
                select(AppSetting.value_json).where(AppSetting.key == "cleanup")
            )
        await engine.dispose()
        return value

    assert asyncio.run(read()) is True


async def _start(supervisor: JobSupervisor, coro: object) -> Job:
    return supervisor.start("worker", coro)  # type: ignore[arg-type]


def test_jobs_api_cancel(client: TestClient) -> None:
    supervisor: JobSupervisor = client.app.state.supervisor  # type: ignore[attr-defined]
    job: Job = client.portal.call(lambda: _start(supervisor, asyncio.sleep(60)))  # type: ignore[union-attr]
    with client.websocket_connect("/ws") as ws:
        assert client.post(f"/api/v1/jobs/{job.id}/cancel").status_code == 202
        message = ws.receive_json()
    assert message["type"] == "job.updated" and message["job"]["status"] == "cancelled"
    assert client.post(f"/api/v1/jobs/{job.id}/cancel").status_code == 409
    assert client.post("/api/v1/jobs/nope/cancel").status_code == 404


async def test_stop_cancels_once_and_lets_cleanup_finish() -> None:
    supervisor = JobSupervisor()
    cleaned: list[str] = []

    async def slow_cleanup() -> None:
        try:
            await asyncio.sleep(60)
        finally:
            await asyncio.sleep(0.2)  # longer than grace: must not be interrupted
            cleaned.append("done")

    job = supervisor.start("slow", slow_cleanup())
    await asyncio.sleep(0)
    await supervisor.stop(grace=0.05)
    assert cleaned == ["done"]
    assert job.task.done() and job.task.cancelled()


async def test_stop_waits_for_a_job_that_swallows_cancel() -> None:
    supervisor = JobSupervisor()

    async def stubborn() -> str:
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            await asyncio.sleep(0.15)  # ignores the cancel, finishes on its own
        return "finished"

    job = supervisor.start("stubborn", stubborn())
    await asyncio.sleep(0)
    await supervisor.stop(grace=0.05)
    assert job.task.done() and job.task.result() == "finished"
    assert all(j.task.done() for j in supervisor.list())


async def test_stop_does_not_recancel_a_manually_cancelled_job() -> None:
    supervisor = JobSupervisor()
    cleaned: list[str] = []

    async def slow_cleanup() -> None:
        try:
            await asyncio.sleep(60)
        finally:
            await asyncio.sleep(0.2)  # longer than grace: must not be interrupted
            cleaned.append("done")

    job = supervisor.start("slow", slow_cleanup())
    await asyncio.sleep(0)
    assert supervisor.cancel(job.id)
    assert not supervisor.cancel(job.id)  # already cancelling: no second cancel
    await asyncio.sleep(0.01)  # the job is now inside its finally
    await supervisor.stop(grace=0.05)
    assert cleaned == ["done"]
    assert job.status == "cancelled"


async def test_progress_is_sent_at_most_twice_a_second_and_when_complete() -> None:
    sent: list[tuple[int | None, int | None]] = []
    supervisor = JobSupervisor(on_change=lambda j: sent.append((j.done, j.total)))
    job = supervisor.start("download", asyncio.sleep(60))
    sent.clear()
    for done in range(0, 1000, 10):  # a burst of chunks
        supervisor.progress(job, done, 1000)
    assert sent == [(0, 1000)] and (job.done, job.total) == (990, 1000)
    supervisor.progress(job, 1000, 1000)
    assert sent[-1] == (1000, 1000)
    supervisor.cancel(job.id)
    await asyncio.wait([job.task])
