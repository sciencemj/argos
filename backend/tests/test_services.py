"""Concurrency of the single write path: stale session copies and the write lock."""

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from argos import services
from argos.config import Settings
from argos.db import make_engine, make_sessionmaker
from argos.models import Event, EventLog, Space, Task
from argos.ws import Hub

Maker = async_sessionmaker[AsyncSession]


@pytest.fixture
async def maker(settings: Settings) -> AsyncIterator[Maker]:
    engine = make_engine(settings.db_url)
    yield make_sessionmaker(engine)
    await engine.dispose()


async def _task(session: AsyncSession, hub: Hub) -> Task:
    space = await services.create(session, hub, Space, {"name": "s", "slug": "s"}, "user")
    return await services.create(session, hub, Task, {"space_id": space.id, "title": "a"}, "user")


async def _latest(session: AsyncSession) -> EventLog:
    query = select(EventLog).order_by(EventLog.seq.desc()).limit(1)
    entry = await session.scalar(query.execution_options(populate_existing=True))
    assert entry is not None
    return entry


async def test_update_reads_the_committed_row_not_a_stale_copy(maker: Maker) -> None:
    hub = Hub()
    async with maker() as a, maker() as b:
        task = await _task(a, hub)  # `a` keeps its copy (title "a") in its identity map
        await services.update(b, hub, Task, task.id, {"title": "b"}, "user")
        await services.update(a, hub, Task, task.id, {"notes": "n"}, "user")
        entry = await _latest(a)
    assert entry.before_json is not None and entry.after_json is not None
    assert entry.before_json["title"] == "b"
    assert (entry.after_json["title"], entry.after_json["notes"]) == ("b", "n")


async def test_undo_does_not_skip_an_edit_committed_by_another_session(maker: Maker) -> None:
    hub = Hub()
    async with maker() as a, maker() as b:
        task = await _task(a, hub)
        task_id, created = task.id, await _latest(a)
        created_id, created_seq = created.id, created.seq
        await services.update(b, hub, Task, task_id, {"title": "b"}, "user")
        with pytest.raises(services.ConflictError) as error:
            await services.undo(a, hub, created_id, "user")
        assert error.value.code == "undo_stale"
    async with maker() as c:
        kept = await c.get(Task, task_id)
        assert kept is not None and kept.title == "b"
        undone = await c.get(EventLog, created_seq)
        assert undone is not None and undone.undone_at is None


async def test_writers_wait_for_the_write_lock(maker: Maker) -> None:
    hub = Hub()
    async with maker() as a, maker() as b:
        task = await _task(a, hub)
        async with services.write_lock(a):
            other = asyncio.create_task(
                services.update(b, hub, Task, task.id, {"title": "b"}, "user")
            )
            await asyncio.sleep(0.2)
            assert not other.done()  # blocked until `a` commits
        await other
        assert (await b.get(Task, task.id, populate_existing=True)).title == "b"  # type: ignore[union-attr]


@pytest.mark.parametrize(
    ("timed", "exdates", "ok"),
    [
        (True, ["2026-12-14T01:00:00+00:00"], True),
        (True, ["2026-12-14T01:00:00"], False),  # no offset
        (True, ["2026-12-14"], False),  # a date on a timed series
        (True, ["2026-12-14Txx"], False),
        (False, ["2026-12-14"], True),
        (False, ["20261214"], False),  # not normalized (the API does that)
        (False, ["2026-02-30"], False),  # ten characters, not a date
        (False, ["2026-12-14T00:00:00+00:00"], False),
    ],
)
async def test_service_level_exdate_check_parses_values(
    maker: Maker, timed: bool, exdates: list[str], ok: bool
) -> None:
    """Writers that skip the API schemas (sync, agents) get the same check."""
    hub = Hub()
    async with maker() as session:
        space = await services.create(session, hub, Space, {"name": "s", "slug": "s"}, "user")
        data: dict[str, object] = {"space_id": space.id, "title": "x", "exdates": exdates}
        if timed:
            data["starts_at"] = datetime(2026, 12, 7, 1, tzinfo=UTC)
        else:
            data["start_date"] = date(2026, 12, 7)
        if ok:
            await services.create(session, hub, Event, data, "user")
        else:
            with pytest.raises(services.InvalidError):
                await services.create(session, hub, Event, data, "user")
