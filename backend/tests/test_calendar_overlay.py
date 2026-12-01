"""Calendar events Argos may not write (v0.2.2): their channel is Argos's own overlay
(kept by calendar UID across re-syncs), agents see where each event lives and whether
it is editable, a change Argos cannot make fails before any approval, and create_event
refuses an exact duplicate unless forced."""

from collections.abc import AsyncIterator
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from argos import argos_tools, services
from argos.config import Settings
from argos.db import make_engine, make_sessionmaker
from argos.harness import ToolContext
from argos.models import Channel, ChannelKind, Event, EventChannel, SourceLink

DAY = date(2026, 11, 22)


@pytest.fixture
async def maker(settings: Settings) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = make_engine(settings.db_url)
    yield make_sessionmaker(engine)
    await engine.dispose()


async def setup(maker: async_sessionmaker[AsyncSession]) -> dict[str, Any]:
    async with maker() as s:
        daily = Channel(name="일상", kind=ChannelKind.PERSONAL)
        course = Channel(name="비즈니스애널리틱스II", kind=ChannelKind.COURSE)
        s.add_all([daily, course])
        await s.flush()
        work = Event(
            channel_id=daily.id,
            title="BA 데이터 전처리 및 2 (b)",
            start_date=DAY,
            end_date=date(2026, 11, 23),
        )
        s.add(work)
        await s.flush()
        s.add(
            SourceLink(
                object_type="event",
                object_id=work.id,
                source="icloud",
                external_id="/cal/work/1.ics",
                container="/cal/work/",
                container_name="직장",
                uid="uid-1",
                read_only=True,
            )
        )
        await s.commit()
        return {"daily": daily.id, "course": course.id, "event": work.id}


def ctx(maker: async_sessionmaker[AsyncSession], tmp_path: Path) -> ToolContext:
    return ToolContext(workspace=tmp_path, agent="claude", sessionmaker=maker)


async def test_schedule_says_where_events_live(
    maker: async_sessionmaker[AsyncSession], tmp_path: Path
) -> None:
    ids = await setup(maker)
    [event] = await argos_tools.get_schedule(ctx(maker, tmp_path), "2026-11-22", "2026-11-23")
    assert (event["id"], event["source"], event["calendar"], event["editable"]) == (
        ids["event"],
        "calendar",
        "직장",
        False,
    )


async def test_channel_change_works_and_edits_fail_with_the_hint(
    maker: async_sessionmaker[AsyncSession], tmp_path: Path
) -> None:
    ids = await setup(maker)
    tools = ctx(maker, tmp_path)
    moved = await argos_tools.update_event(tools, ids["event"], channel="비즈니스애널리틱스II")
    assert (moved["channel"], moved["editable"]) == ("비즈니스애널리틱스II", False)
    async with maker() as s:  # remembered by calendar UID
        row = await s.scalar(select(EventChannel).where(EventChannel.uid == "uid-1"))
        assert row is not None and row.channel_id == ids["course"]
    with pytest.raises(services.ConflictError, match="'직장' 캘린더 일정이라") as edit:
        await argos_tools.update_event(tools, ids["event"], title="고침")
    assert "update_event의 channel" in str(edit.value)
    with pytest.raises(services.ConflictError, match="수정·삭제할 수 없어요"):
        await argos_tools.delete_event(tools, ids["event"])
    # The harness asks before running delete: its precheck refuses first.
    precheck = argos_tools.tool_def(argos_tools.ARGOS_TOOLS["delete_event"]).precheck
    assert precheck is not None
    with pytest.raises(services.ConflictError):
        await precheck({"event_id": ids["event"]}, tools)
    channel_only = argos_tools.tool_def(argos_tools.ARGOS_TOOLS["update_event"]).precheck
    assert channel_only is not None
    await channel_only({"event_id": ids["event"], "channel": "일상"}, tools)  # allowed


async def test_create_event_refuses_a_duplicate_unless_forced(
    maker: async_sessionmaker[AsyncSession], tmp_path: Path
) -> None:
    ids = await setup(maker)
    tools = ctx(maker, tmp_path)
    with pytest.raises(services.ConflictError, match=ids["event"]) as refused:
        await argos_tools.create_event(
            tools, "BA 데이터  전처리 및 2 (b)", "비즈니스애널리틱스II", "2026-11-22"
        )
    assert "'직장' 캘린더" in str(refused.value) and "force=true" in str(refused.value)
    copy = await argos_tools.create_event(
        tools, "BA 데이터 전처리 및 2 (b)", "비즈니스애널리틱스II", "2026-11-22", force=True
    )
    # Listed once: the copy folds into the calendar's original.
    [event] = await argos_tools.get_schedule(tools, "2026-11-22", "2026-11-23")
    assert (event["id"], event["duplicates"]) == (ids["event"], [copy["id"]])
    # A different day or title is a different event.
    other = await argos_tools.create_event(tools, "BA 데이터 전처리 및 2 (b)", "일상", "2026-11-23")
    assert other["source"] == "argos" and other["editable"] is True


async def test_synced_series_times_and_delete_fail_before_approval(
    maker: async_sessionmaker[AsyncSession], tmp_path: Path
) -> None:
    ids = await setup(maker)
    async with maker() as s:  # a series on a calendar Argos may write
        series = Event(
            channel_id=ids["daily"],
            title="스터디",
            start_date=DAY,
            rrule="FREQ=WEEKLY",
        )
        s.add(series)
        await s.flush()
        s.add(
            SourceLink(
                object_type="event", object_id=series.id, source="icloud",
                external_id="/cal/argos/s.ics", container="/cal/argos/",
                container_name="Argos", uid="uid-s", read_only=False,
            )
        )  # fmt: skip
        await s.commit()
        series_id = series.id
    tools = ctx(maker, tmp_path)
    update = argos_tools.tool_def(argos_tools.ARGOS_TOOLS["update_event"]).precheck
    delete = argos_tools.tool_def(argos_tools.ARGOS_TOOLS["delete_event"]).precheck
    assert update is not None and delete is not None
    with pytest.raises(services.ConflictError, match="반복 일정은 캘린더 앱에서 고쳐 주세요"):
        await update({"event_id": series_id, "start": "2026-11-23"}, tools)
    with pytest.raises(services.ConflictError, match="반복 일정은"):
        await delete({"event_id": series_id}, tools)
    # Its title and its channel may still change from Argos.
    await update({"event_id": series_id, "title": "스터디 (새)"}, tools)
    moved = await argos_tools.update_event(tools, series_id, channel="비즈니스애널리틱스II")
    assert moved["channel"] == "비즈니스애널리틱스II"


async def _imported(
    maker: async_sessionmaker[AsyncSession], channel_id: str, uid: str, **fields: Any
) -> str:
    """An event read from the user's own calendar (not Argos's), filed in `channel_id`."""
    async with maker() as s:
        event = Event(channel_id=channel_id, **fields)
        s.add(event)
        await s.flush()
        s.add(
            SourceLink(
                object_type="event", object_id=event.id, source="icloud",
                external_id=f"/cal/personal/{uid}.ics", container="/cal/personal/",
                container_name="개인", uid=uid, read_only=True,
            )
        )  # fmt: skip
        await s.commit()
        return event.id


async def test_agents_see_imported_events_and_do_not_add_them_again(
    maker: async_sessionmaker[AsyncSession], tmp_path: Path
) -> None:
    """The calendar says 14:00-15:30 "알고리즘 중간고사"; an agent told about the exam
    writes "중간고사" at 14:00 with no end (+1h). Overlapping time, a contained title:
    the same event, wherever it was filed."""
    ids = await setup(maker)
    tools = ctx(maker, tmp_path)
    exam = await _imported(
        maker,
        ids["course"],
        "exam-1",
        title="알고리즘 중간고사",
        starts_at=datetime(2026, 11, 24, 5, 0, tzinfo=UTC),
        ends_at=datetime(2026, 11, 24, 6, 30, tzinfo=UTC),
    )
    [seen] = await argos_tools.get_schedule(tools, "2026-11-24", "2026-11-25")
    assert (seen["id"], seen["source"], seen["calendar"]) == (exam, "calendar", "개인")

    with pytest.raises(services.ConflictError, match=exam) as refused:
        await argos_tools.create_event(tools, "중간고사", "일상", "2026-11-24T14:00:00+09:00")
    message = str(refused.value)
    assert "'알고리즘 중간고사'" in message and "'개인' 캘린더" in message
    assert "#비즈니스애널리틱스II" in message and "새로 만들지 않았어요" in message
    # Spacing, case and punctuation do not make it new; a later start inside it neither.
    with pytest.raises(services.ConflictError, match=exam):
        await argos_tools.create_event(
            tools, "알고리즘-중간 고사", "일상", "2026-11-24T14:30:00+09:00",
            "2026-11-24T15:00:00+09:00",
        )  # fmt: skip
    async with maker() as s:
        assert len((await s.scalars(select(Event))).all()) == 2  # nothing was inserted

    # Not the same: another title, a time that does not overlap, or an all-day event.
    await argos_tools.create_event(tools, "스터디", "일상", "2026-11-24T14:00:00+09:00")
    await argos_tools.create_event(tools, "중간고사", "일상", "2026-11-24T16:00:00+09:00")
    await argos_tools.create_event(tools, "중간고사", "일상", "2026-11-24")


async def test_an_occurrence_of_an_imported_series_is_a_duplicate(
    maker: async_sessionmaker[AsyncSession], tmp_path: Path
) -> None:
    ids = await setup(maker)
    tools = ctx(maker, tmp_path)
    series = await _imported(
        maker,
        ids["daily"],
        "yoga-1",
        title="요가",
        starts_at=datetime(2026, 11, 2, 10, 0, tzinfo=UTC),
        ends_at=datetime(2026, 11, 2, 11, 0, tzinfo=UTC),
        rrule="FREQ=WEEKLY",
    )
    with pytest.raises(services.ConflictError, match=series):
        await argos_tools.create_event(
            tools, "요가", "일상", "2026-11-30T19:00:00+09:00", "2026-11-30T20:00:00+09:00"
        )
    made = await argos_tools.create_event(
        tools, "요가", "일상", "2026-12-01T19:00:00+09:00", force=False
    )  # a Tuesday: no occurrence
    assert made["source"] == "argos"


def test_same_title_is_loose_but_not_too_loose() -> None:
    same = services._same_title  # pyright: ignore[reportPrivateUsage]
    assert same("BA 데이터  전처리 (b)", "ba 데이터 전처리 b")
    assert same("중간고사", "알고리즘 중간고사")
    assert not same("시", "시험")  # one letter is too little to call it the same
    assert not same("중간고사", "기말고사")


def test_a_title_never_matches_inside_a_word() -> None:
    same = services._same_title  # pyright: ignore[reportPrivateUsage]
    assert not same("AI", "Haircut")
    assert not same("Haircut", "AI")
    assert same("AI", "AI 세미나")
    assert same("중간고사", "알고리즘 중간 고사")  # whole words, spacing aside
    assert not same("중간", "중간고사")  # a piece of a word
    assert not same("ab", "ba")  # equal length, different


async def test_zero_length_events_match_at_their_instant(
    maker: async_sessionmaker[AsyncSession], tmp_path: Path
) -> None:
    ids = await setup(maker)
    tools = ctx(maker, tmp_path)
    at = datetime(2026, 11, 24, 5, 0, tzinfo=UTC)  # 14:00 KST
    alarm = await _imported(maker, ids["daily"], "alarm", title="약 먹기", starts_at=at, ends_at=at)
    instant = "2026-11-24T14:00:00+09:00"
    with pytest.raises(services.ConflictError, match=alarm):
        await argos_tools.create_event(tools, "약 먹기", "일상", instant, instant)
    with pytest.raises(services.ConflictError, match=alarm):  # an hour starting there
        await argos_tools.create_event(tools, "약 먹기", "일상", instant)
    meeting = await _imported(
        maker,
        ids["daily"],
        "meet",
        title="회의",
        starts_at=datetime(2026, 11, 25, 5, 0, tzinfo=UTC),
        ends_at=datetime(2026, 11, 25, 6, 0, tzinfo=UTC),
    )
    end = "2026-11-25T15:00:00+09:00"  # an instant at its end is inside it
    with pytest.raises(services.ConflictError, match=meeting):
        await argos_tools.create_event(tools, "회의", "일상", end, end)
    # Back to back is not the same meeting.
    await argos_tools.create_event(tools, "회의", "일상", end, "2026-11-25T16:00:00+09:00")


async def test_cancelled_occurrences_are_not_duplicates(
    maker: async_sessionmaker[AsyncSession], tmp_path: Path
) -> None:
    ids = await setup(maker)
    tools = ctx(maker, tmp_path)
    await _imported(
        maker,
        ids["daily"],
        "yoga-2",
        title="요가",
        starts_at=datetime(2026, 11, 2, 10, 0, tzinfo=UTC),
        ends_at=datetime(2026, 11, 2, 11, 0, tzinfo=UTC),
        rrule="FREQ=WEEKLY",
        exdates=["2026-11-09T10:00:00+00:00"],  # cancelled on the phone
    )
    made = await argos_tools.create_event(
        tools, "요가", "일상", "2026-11-09T19:00:00+09:00", "2026-11-09T20:00:00+09:00"
    )
    assert made["source"] == "argos"
    with pytest.raises(services.ConflictError):  # the next week still has it
        await argos_tools.create_event(tools, "요가", "일상", "2026-11-16T19:00:00+09:00")


async def test_an_imported_event_and_its_link_are_one_commit(
    maker: async_sessionmaker[AsyncSession],
) -> None:
    """If the link cannot be written, the event is not left behind: the next sync would
    import it again as a second copy."""
    ids = await setup(maker)  # holds a link for /cal/work/1.ics

    def link() -> SourceLink:
        return SourceLink(
            source="icloud", external_id="/cal/work/1.ics", container="/cal/work/",
            container_name="직장", uid="uid-again", read_only=True,
        )  # fmt: skip

    async with maker() as s:
        with pytest.raises(IntegrityError):
            await services.create_event(
                s, channel_id=ids["daily"], title="다시", start_date=DAY, actor="sync:icloud",
                link=link(),
            )  # fmt: skip
        await s.rollback()
    async with maker() as s:
        assert [e.title for e in (await s.scalars(select(Event))).all()] == [
            "BA 데이터 전처리 및 2 (b)"
        ]
        made = await services.create_event(
            s, channel_id=ids["daily"], title="새 일정", start_date=DAY, actor="sync:icloud",
            link=SourceLink(
                source="icloud", external_id="/cal/work/2.ics", container="/cal/work/",
                container_name="직장", uid="uid-2", read_only=True,
            ),
        )  # fmt: skip
    async with maker() as s:
        row = await s.scalar(select(SourceLink).where(SourceLink.uid == "uid-2"))
        assert row is not None
        assert (row.object_type, row.object_id) == ("event", made.id)
        assert row.local_updated_at == made.updated_at
