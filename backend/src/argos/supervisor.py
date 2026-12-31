import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

from argos.models import new_id, utcnow

log = logging.getLogger(__name__)

JobStatus = Literal["running", "done", "failed", "cancelled"]


async def restarting(loop: Callable[[], Awaitable[object]], retry: float = 30.0) -> None:
    """A timer that fails is logged and started again: one bad tick never stops it."""
    while True:
        try:
            await loop()
            return
        except Exception:
            log.exception("timer failed; starting again in %ss", retry)
            await asyncio.sleep(retry)


@dataclass
class Job:
    id: str
    label: Callable[[], str]
    kind: str
    task: asyncio.Task[Any] = field(repr=False)
    status: JobStatus = "running"
    started_at: datetime = field(default_factory=utcnow)
    finished_at: datetime | None = None
    error: str | None = None
    ref: str | None = None  # what it works on, e.g. an agent run id
    log: list[str] = field(default_factory=list[str])
    # Bytes (or other units) of work done out of `total`, for a progress bar.
    done: int | None = None
    total: int | None = None
    shown_at: float = field(default=0.0, repr=False)  # when progress was last sent

    @property
    def name(self) -> str:
        return self.label()

    def note(self, line: str, keep: int = 20) -> None:
        """A log line the Process Manager shows (the latest `keep` are kept)."""
        self.log = [*self.log, line][-keep:]


class JobSupervisor:
    """Owns every background task (bots, syncs, indexing…): start, track, cancel, and at
    shutdown cancel and await them all before the database engine is disposed."""

    def __init__(self, on_change: Callable[[Job], None] | None = None, history: int = 100):
        self._jobs: dict[str, Job] = {}
        self._on_change = on_change
        self._history = history
        self._closed = False
        # Tasks already sent a cancel (by cancel() or stop()): never cancelled again, so
        # their cleanup (finally) is not interrupted. Emptied as tasks finish.
        self._cancelled: set[asyncio.Task[Any]] = set()

    def start(
        self,
        name: str | Callable[[], str],  # called each time: follows the app's language
        coro: Coroutine[Any, Any, Any],
        *,
        kind: str = "task",
        ref: str | None = None,
    ) -> Job:
        if self._closed:
            coro.close()
            raise RuntimeError("supervisor is shut down")

        def label() -> str:
            return name() if callable(name) else name

        task = asyncio.create_task(coro, name=label())
        job = Job(id=new_id(), label=label, kind=kind, task=task, ref=ref)
        self._jobs[job.id] = job
        job.task.add_done_callback(lambda _t: self._finished(job))
        self._notify(job)
        return job

    def get(self, job_id: str) -> Job | None:
        return self._jobs.get(job_id)

    def list(self, status: str | None = None, kind: str | None = None) -> list[Job]:
        """Newest first."""
        jobs = [
            j
            for j in self._jobs.values()
            if (status is None or j.status == status) and (kind is None or j.kind == kind)
        ]
        return sorted(jobs, key=lambda j: j.started_at, reverse=True)

    def note(self, job: Job, line: str) -> None:
        job.note(line)
        self._notify(job)

    def progress(self, job: Job, done: int, total: int, every: float = 0.5) -> None:
        """Records progress, sent at most every `every` seconds (and when it completes):
        jobs live in memory, so only the websocket sees these."""
        job.done, job.total = done, total
        now = time.monotonic()
        if done >= total or now - job.shown_at >= every:
            job.shown_at = now
            self._notify(job)

    def cancel(self, job_id: str) -> bool:
        """False when the job is unknown, finished or already cancelled."""
        job = self._jobs.get(job_id)
        if job is None or job.task.done() or job.task in self._cancelled:
            return False
        self._cancelled.add(job.task)
        return job.task.cancel()

    async def stop(self, grace: float = 10.0) -> None:
        """Refuses new jobs, cancels each job once and waits until none is left. A job is
        never cancelled twice, so its cleanup (finally) runs to the end; one still running
        after `grace` seconds is logged and waited for."""
        self._closed = True
        while live := [j.task for j in self._jobs.values() if not j.task.done()]:
            for task in live:
                if task not in self._cancelled:
                    self._cancelled.add(task)
                    task.cancel()
            _, pending = await asyncio.wait(live, timeout=grace)
            if pending:
                names = ", ".join(t.get_name() for t in pending)
                log.warning("jobs still finishing after cancel, waiting: %s", names)

    def _finished(self, job: Job) -> None:
        self._cancelled.discard(job.task)
        job.finished_at = utcnow()
        if job.task.cancelled():
            job.status = "cancelled"
        elif (exc := job.task.exception()) is not None:
            job.status = "failed"
            job.error = f"{type(exc).__name__}: {exc}"
        else:
            job.status = "done"
        self._notify(job)
        finished = [j for j in self._jobs.values() if j.finished_at is not None]
        for old in sorted(finished, key=lambda j: j.started_at)[: -self._history or None]:
            del self._jobs[old.id]

    def _notify(self, job: Job) -> None:
        if self._on_change is not None:
            self._on_change(job)
