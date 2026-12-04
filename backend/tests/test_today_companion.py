import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession

from argos import services, today_companion
from argos.config import Settings
from argos.db import make_engine, make_sessionmaker
from argos.models import Channel, Event, Task, TaskStatus

TZ = ZoneInfo("Asia/Seoul")
# Friday 2026-12-04, 09:40 in Seoul.
NOW = datetime(2026, 12, 4, 9, 40, tzinfo=TZ).astimezone(UTC)


def at(hour: int, minute: int = 0, days: int = 0) -> datetime:
    return (datetime(2026, 12, 4, hour, minute, tzinfo=TZ) + timedelta(days=days)).astimezone(UTC)


async def course(session: AsyncSession) -> Channel:
    area = await services.create_area(session, name="학업", actor="user")
    return await services.create_channel(session, name="운영체제", area_id=area.id, actor="user")


async def day_with_lectures(session: AsyncSession) -> tuple[Channel, Task]:
    channel = await course(session)
    for start, end, title in ((at(9, 45), at(11, 45), "기계학습"), (at(13), at(14, 15), "재무")):
        await services.create_event(
            session, channel_id=channel.id, title=title, starts_at=start, ends_at=end, actor="user"
        )
    task = await services.create_task(
        session, channel_id=channel.id, title="과제 3", due_at=at(23, 59, days=1), actor="user"
    )
    return channel, task


async def card(session: AsyncSession, sid: str, now: datetime = NOW) -> today_companion.Suggestion:
    result = await today_companion.build(session, now=now, tz=TZ)
    return next(s for s in result.suggestions if s.id == sid)


Action = Literal["accept", "dismiss", "undo"]


async def act(
    session: AsyncSession,
    sid: str,
    action: Action,
    option: str | None,
    token: str | None = None,
    now: datetime = NOW,
) -> None:
    """Acts on the card as the page would: with the token it was just shown."""
    if token is None:
        token = (await card(session, sid, now)).token
    await today_companion.act(
        session, sid, action=action, token=token, option=option, language="ko", now=now, tz=TZ
    )


def test_free_slots_skip_short_gaps_and_clip_to_the_window() -> None:
    busy = [(500, 600), (630, 700), (760, 900)]
    assert today_companion.free_slots(busy, 540, 1260) == [(700, 760), (900, 1260)]
    assert today_companion.free_slots([], 540, 600) == [(540, 600)]
    assert today_companion.free_slots([(0, 2000)], 540, 1260) == []


def test_korean_particles_follow_the_last_syllable() -> None:
    assert today_companion.josa("과제 3", "은", "는") == "과제 3은"
    assert today_companion.josa("운영체제", "을", "를") == "운영체제를"
    assert today_companion.josa("일정", "으로", "로") == "일정으로"
    assert today_companion.josa("할 일", "으로", "로") == "할 일로"
    assert today_companion.josa("Lab", "은", "는") == "Lab은(는)"


async def test_free_gap_after_now_becomes_a_focus_proposal(session: AsyncSession) -> None:
    channel, task = await day_with_lectures(session)
    result = await today_companion.build(session, now=NOW, tz=TZ)

    lead = result.suggestions[0]
    assert lead.id == f"focus-{task.id}" and lead.state == "pending"
    assert (lead.slot_start, lead.slot_end) == (11 * 60 + 45, 13 * 60)
    assert "과제 3" in lead.title.ko and lead.channel_id == channel.id
    assert "과제 3을" in result.briefing.headline.ko
    assert result.briefing.headline.ko.startswith("좋은 아침이에요.")
    assert "다음은 09:45 기계학습이에요" in result.briefing.body.ko

    kinds = [(b.kind, b.start, b.end) for b in result.ribbon.blocks]
    assert kinds == [
        ("event", 585, 705),
        ("suggestion", 705, 780),
        ("event", 780, 855),
    ]
    assert result.ribbon.now == 580


async def test_accepting_a_focus_block_writes_an_event_and_undo_removes_it(
    session: AsyncSession,
) -> None:
    _, task = await day_with_lectures(session)
    sid = f"focus-{task.id}"
    await act(session, sid, "accept", None)

    result = await today_companion.build(session, now=NOW, tz=TZ)
    card = next(s for s in result.suggestions if s.id == sid)
    assert card.state == "accepted" and card.result is not None
    solid = [b for b in result.ribbon.blocks if b.suggestion_id == sid]
    assert [(b.kind, b.start, b.end) for b in solid] == [("event", 705, 780)]
    event = await session.get(Event, solid[0].event_id)
    assert event is not None and event.title == "과제 3 시작하기"

    await act(session, sid, "undo", None)
    session.expire_all()
    assert await session.get(Event, solid[0].event_id) is None
    again = await today_companion.build(session, now=NOW, tz=TZ)
    assert next(s for s in again.suggestions if s.id == sid).state == "pending"


async def test_dismissed_proposals_stay_dismissed_that_day(session: AsyncSession) -> None:
    _, task = await day_with_lectures(session)
    sid = f"focus-{task.id}"
    await act(session, sid, "dismiss", None)
    result = await today_companion.build(session, now=NOW, tz=TZ)
    assert sid not in [s.id for s in result.suggestions]
    assert not [b for b in result.ribbon.blocks if b.kind == "suggestion"]

    tomorrow = await today_companion.build(session, now=NOW + timedelta(days=1), tz=TZ)
    assert sid in [s.id for s in tomorrow.suggestions]  # a new day asks again
    state = await services.get_setting(session, today_companion.STATE_KEY)
    assert state["day"] == "2026-12-04" and sid in state["dismissed"]


async def test_overdue_tasks_move_to_tomorrow_and_back(session: AsyncSession) -> None:
    channel = await course(session)
    late = await services.create_task(
        session, channel_id=channel.id, title="실습 5", due_at=at(18, days=-3), actor="user"
    )
    late_id = late.id
    result = await today_companion.build(session, now=NOW, tz=TZ)
    card = next(s for s in result.suggestions if s.id == "overdue")
    assert [o.key for o in card.options] == ["done", "postpone"]
    assert "실습 5" in card.title.ko

    await act(session, "overdue", "accept", "postpone")
    session.expire_all()
    moved = await session.get(Task, late_id)
    assert moved is not None and moved.due_at == at(18, days=1)

    await act(session, "overdue", "undo", None)
    session.expire_all()
    back = await session.get(Task, late_id)
    assert back is not None and back.due_at == at(18, days=-3)
    assert back.status == TaskStatus.TODO


async def test_what_argos_did_lists_sync_changes_with_undo(session: AsyncSession) -> None:
    channel = await course(session)
    task = await services.create_task(
        session, channel_id=channel.id, title="재무 과제 4", due_at=at(23, 59, days=6), actor="user"
    )
    await services.update_task(session, task.id, {"due_at": at(23, 59, days=11)}, "system:lms")
    made = await services.create_task(
        session, channel_id=channel.id, title="발표 준비", actor="agent:argos"
    )
    task_id, made_id = task.id, made.id

    result = await today_companion.build(session, now=datetime.now(UTC), tz=TZ)
    texts = {a.text.ko: a for a in result.autonomous_actions}
    moved = next(a for t, a in texts.items() if "재무 과제 4 마감을" in t)
    assert moved.undoable and moved.source.ko.startswith("LMS")
    assert moved.href == f"/c/{channel.id}/kanban?task={task.id}"
    created = next(a for t, a in texts.items() if "발표 준비" in t)
    assert created.undoable and created.source.ko.startswith("@argos")
    assert not any("user" in a.source.ko for a in result.autonomous_actions)

    await today_companion.undo_action(session, moved.id, now=datetime.now(UTC), tz=TZ)
    await today_companion.undo_action(session, created.id, now=datetime.now(UTC), tz=TZ)
    session.expire_all()
    reverted = await session.get(Task, task_id)
    assert reverted is not None and reverted.due_at == at(23, 59, days=6)
    assert await session.get(Task, made_id) is None

    after = await today_companion.build(session, now=datetime.now(UTC), tz=TZ)
    done = next(a for a in after.autonomous_actions if a.id == moved.id)
    assert done.undone and not done.undoable


def test_companion_api_lists_main_memories_and_forgets_them(
    client: TestClient, settings: Settings
) -> None:
    async def remember() -> str:
        engine = make_engine(settings.db_url)
        async with make_sessionmaker(engine)() as s:
            memory = await services.remember(
                s, services.MAIN_MEMORY, "과제는 마감 전날 밤에 시작하는 편", "agent:argos"
            )
        await engine.dispose()
        return memory.id

    memory_id = asyncio.run(remember())
    body = client.get("/api/v1/today/companion").json()
    assert set(body) >= {"briefing", "ribbon", "autonomous_actions", "suggestions", "memories"}
    assert body["ribbon"]["start"] == 540 and body["ribbon"]["end"] == 1260
    assert [m["id"] for m in body["memories"]] == [memory_id]

    assert client.delete(f"/api/v1/memories/{memory_id}").status_code == 204
    assert client.get("/api/v1/today/companion").json()["memories"] == []
    assert client.delete(f"/api/v1/memories/{memory_id}").status_code == 404

    missing = client.post(
        "/api/v1/today/suggestions/focus-nope/act", json={"action": "accept", "token": "x"}
    )
    assert missing.status_code == 404


async def test_two_tabs_accepting_the_same_focus_block_make_one_event(
    session: AsyncSession, settings: Settings
) -> None:
    _, task = await day_with_lectures(session)
    sid = f"focus-{task.id}"
    token = (await card(session, sid)).token
    engine = make_engine(settings.db_url)
    makers = make_sessionmaker(engine)

    async def accept() -> str:
        async with makers() as other:
            try:
                await act(other, sid, "accept", None, token=token)
            except services.ConflictError:
                return "conflict"
            return "ok"

    outcomes = await asyncio.gather(accept(), accept())
    await engine.dispose()
    assert sorted(outcomes) == ["conflict", "ok"]
    events = await services.list_events(session, start=at(0), end=at(0, days=1), tz=TZ)
    assert [e.title for e in events].count("과제 3 시작하기") == 1


async def test_a_stale_card_cannot_act_on_a_new_slot_or_batch(session: AsyncSession) -> None:
    channel, task = await day_with_lectures(session)
    sid = f"focus-{task.id}"
    seen = await card(session, sid)
    # The free gap fills up after the page was drawn: the card now means another slot.
    await services.create_event(
        session,
        channel_id=channel.id,
        title="면담",
        starts_at=at(11, 45),
        ends_at=at(12, 30),
        actor="user",
    )
    with pytest.raises(services.ConflictError):
        await act(session, sid, "accept", None, token=seen.token)
    events = await services.list_events(session, start=at(0), end=at(0, days=1), tz=TZ)
    assert "과제 3 시작하기" not in [e.title for e in events]

    late = await services.create_task(
        session, channel_id=channel.id, title="실습 5", due_at=at(18, days=-3), actor="user"
    )
    shown = await card(session, "overdue")
    newer = await services.create_task(
        session, channel_id=channel.id, title="실습 6", due_at=at(18, days=-2), actor="user"
    )
    late_id, newer_id = late.id, newer.id
    with pytest.raises(services.ConflictError):
        await act(session, "overdue", "accept", "done", token=shown.token)
    session.expire_all()
    for task_id in (late_id, newer_id):
        unchanged = await session.get(Task, task_id)
        assert unchanged is not None and unchanged.status == TaskStatus.TODO
    assert shown.target_ids == [late_id]


async def test_accepted_focus_block_is_not_undone_after_the_event_was_moved(
    session: AsyncSession,
) -> None:
    _, task = await day_with_lectures(session)
    sid = f"focus-{task.id}"
    await act(session, sid, "accept", None)
    result = await today_companion.build(session, now=NOW, tz=TZ)
    [block] = [b for b in result.ribbon.blocks if b.suggestion_id == sid]
    assert block.event_id is not None
    await services.update_event(session, block.event_id, {"title": "과제 3 (옮김)"}, "user")
    with pytest.raises(services.ConflictError):
        await act(session, sid, "undo", None)
    assert await session.get(Event, block.event_id) is not None


async def test_stale_or_repeated_undo_of_what_argos_did_is_refused(
    session: AsyncSession,
) -> None:
    channel = await course(session)
    task = await services.create_task(
        session, channel_id=channel.id, title="재무 과제 4", due_at=at(23, 59, days=6), actor="user"
    )
    task_id = task.id
    await services.update_task(session, task_id, {"due_at": at(23, 59, days=11)}, "system:lms")
    now = datetime.now(UTC)
    result = await today_companion.build(session, now=now, tz=TZ)
    [moved] = [a for a in result.autonomous_actions if "마감을" in a.text.ko]

    # The user edits the task afterwards: undoing the sync would throw that away.
    await services.update_task(session, task_id, {"title": "재무 과제 4 (최종)"}, "user")
    after = await today_companion.build(session, now=now, tz=TZ)
    assert not next(a for a in after.autonomous_actions if a.id == moved.id).undoable
    with pytest.raises(services.ConflictError):
        await today_companion.undo_action(session, moved.id, now=now, tz=TZ)
    session.expire_all()
    kept = await session.get(Task, task_id)
    assert kept is not None and kept.due_at == at(23, 59, days=11)


async def test_undone_actions_stay_undone_past_midnight(session: AsyncSession) -> None:
    channel = await course(session)
    made = await services.create_task(
        session, channel_id=channel.id, title="발표 준비", actor="agent:argos"
    )
    made_id = made.id
    now = datetime.now(UTC)
    result = await today_companion.build(session, now=now, tz=TZ)
    [created] = [a for a in result.autonomous_actions if "발표 준비" in a.text.ko]
    await today_companion.undo_action(session, created.id, now=now, tz=TZ)
    assert await session.get(Task, made_id) is None

    # A later build (another local day) still knows it was undone, and a repeat is refused.
    later = now + timedelta(hours=20)
    again = await today_companion.build(session, now=later, tz=TZ)
    shown = next(a for a in again.autonomous_actions if a.id == created.id)
    assert shown.undone and not shown.undoable
    with pytest.raises(services.ConflictError):
        await today_companion.undo_action(session, created.id, now=later, tz=TZ)
    stored = await services.get_setting(session, today_companion.UNDONE_KEY)
    assert created.id in stored


def test_today_cannot_forget_a_bot_memory(client: TestClient, settings: Settings) -> None:
    async def remember() -> str:
        engine = make_engine(settings.db_url)
        async with make_sessionmaker(engine)() as s:
            memory = await services.remember(s, "agent:tutor", "튜터 메모", "agent:tutor")
        await engine.dispose()
        return memory.id

    memory_id = asyncio.run(remember())
    assert client.delete(f"/api/v1/memories/{memory_id}").status_code == 404

    async def still_there() -> list[str]:
        engine = make_engine(settings.db_url)
        async with make_sessionmaker(engine)() as s:
            rows = await services.list_memories(s, "agent:tutor")
        await engine.dispose()
        return [m.id for m in rows]

    assert asyncio.run(still_there()) == [memory_id]


def interrupt_commit(monkeypatch: pytest.MonkeyPatch, session: AsyncSession, nth: int) -> None:
    """The `nth` commit from now fails, as if the app stopped right there."""
    real = session.commit
    calls = 0

    async def commit() -> None:
        nonlocal calls
        calls += 1
        if calls == nth:
            raise RuntimeError("interrupted")
        await real()

    monkeypatch.setattr(session, "commit", commit)


async def accepted_mark(session: AsyncSession, sid: str) -> dict[str, Any] | None:
    state: dict[str, Any] = await services.get_setting(session, today_companion.STATE_KEY) or {}
    accepted: dict[str, dict[str, Any]] = state.get("accepted", {})
    return accepted.get(sid)


@pytest.mark.parametrize("nth", [1, 2])
async def test_an_interrupted_focus_accept_keeps_event_and_mark_together(
    session: AsyncSession, monkeypatch: pytest.MonkeyPatch, nth: int
) -> None:
    _, task = await day_with_lectures(session)
    sid = f"focus-{task.id}"
    token = (await card(session, sid)).token
    interrupt_commit(monkeypatch, session, nth)
    with pytest.raises(RuntimeError):
        await act(session, sid, "accept", None, token=token)
    monkeypatch.undo()
    await session.rollback()

    mark = await accepted_mark(session, sid)
    events = await services.list_events(session, start=at(0), end=at(0, days=1), tz=TZ)
    made = [e for e in events if e.title == "과제 3 시작하기"]
    if nth == 1:  # the write itself failed: neither the event nor the mark
        assert mark is None and made == []
    else:  # after the write: both, and the mark already names the event
        assert mark is not None and [e.id for e in made] == [mark["event_id"]]


@pytest.mark.parametrize("nth", [1, 2])
async def test_an_interrupted_overdue_batch_is_all_or_nothing(
    session: AsyncSession, monkeypatch: pytest.MonkeyPatch, nth: int
) -> None:
    channel = await course(session)
    ids = [
        (
            await services.create_task(
                session,
                channel_id=channel.id,
                title=f"실습 {n}",
                due_at=at(18, days=-n),
                actor="user",
            )
        ).id
        for n in (2, 3, 4)
    ]
    token = (await card(session, "overdue")).token
    interrupt_commit(monkeypatch, session, nth)
    with pytest.raises(RuntimeError):
        await act(session, "overdue", "accept", "done", token=token)
    monkeypatch.undo()
    await session.rollback()

    session.expire_all()
    statuses = {(await session.get(Task, i)).status for i in ids}  # pyright: ignore[reportOptionalMemberAccess]
    mark = await accepted_mark(session, "overdue")
    if nth == 1:
        assert statuses == {TaskStatus.TODO} and mark is None
    else:
        assert statuses == {TaskStatus.DONE}
        assert mark is not None and sorted(mark["tasks"]) == sorted(ids)  # pyright: ignore[reportArgumentType]


async def test_a_card_from_yesterday_cannot_postpone_today(session: AsyncSession) -> None:
    channel = await course(session)
    late = await services.create_task(
        session, channel_id=channel.id, title="실습 5", due_at=at(18, days=-3), actor="user"
    )
    late_id = late.id
    shown = await card(session, "overdue")  # Friday 09:40
    saturday = NOW + timedelta(days=1)
    # Same task, same due date: only the day differs, and the card must not replay.
    assert (await card(session, "overdue", saturday)).target_ids == shown.target_ids
    with pytest.raises(services.ConflictError):
        await act(session, "overdue", "accept", "postpone", token=shown.token, now=saturday)
    session.expire_all()
    kept = await session.get(Task, late_id)
    assert kept is not None and kept.due_at == at(18, days=-3)


async def test_accepted_focus_block_keeps_a_location_added_later(session: AsyncSession) -> None:
    _, task = await day_with_lectures(session)
    sid = f"focus-{task.id}"
    await act(session, sid, "accept", None)
    result = await today_companion.build(session, now=NOW, tz=TZ)
    [block] = [b for b in result.ribbon.blocks if b.suggestion_id == sid]
    assert block.event_id is not None
    event_id = block.event_id
    # Title and times stay as accepted; only the place is filled in.
    await services.update_event(session, event_id, {"location": "도서관 3층"}, "user")
    with pytest.raises(services.ConflictError):
        await act(session, sid, "undo", None)
    session.expire_all()
    kept = await session.get(Event, event_id)
    assert kept is not None and kept.location == "도서관 3층"
    assert (await card(session, sid)).state == "accepted"
