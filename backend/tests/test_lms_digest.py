"""A course's recent-LMS digest (lms_digest.py): items read at once, the summary written in
the background by whatever model is set up, kept until the items change."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from argos import lms_digest, services
from argos.config import Settings
from argos.main import create_app
from argos.models import Channel, LmsDigest, LmsNotice, Message, Task

NOTICE = {
    "id": "11",
    "course_id": "7",
    "kind": "announcement",
    "title": "중간고사 안내",
    "text": "중간고사는 12월 10일 공학관 101호에서 봅니다. 범위는 3~7장.",
    "url": "https://lms.example/courses/7/announcements/11",
    "due_at": None,
    "file": None,
}
ASSIGNMENT = {
    "id": "21",
    "course_id": "7",
    "kind": "assignment",
    "title": "과제 3",
    "text": "정렬 알고리즘 구현",
    "url": "https://lms.example/courses/7/assignments/21",
    "due_at": datetime(2026, 12, 8, 14, 59, tzinfo=UTC),
    "file": None,
}
ACTIVITY = NOTICE | {"id": "31", "kind": "activity", "title": "공지 등록됨"}


class FakeText:
    def __init__(
        self, reply: str | Exception = "- 12/10 중간고사 (101호)\n- 과제 3 12/8 마감"
    ) -> None:
        self.reply = reply
        self.prompts: list[tuple[str, str]] = []

    async def complete(self, system: str, user: str, *, max_tokens: int) -> str:
        self.prompts.append((system, user))
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


@pytest.fixture
def model() -> FakeText:
    return FakeText()


@pytest.fixture
def app(settings: Settings, model: FakeText) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as client:
        state = state_of(client)
        state.lms_digests._text_model = lambda: model  # pyright: ignore[reportPrivateUsage]
        state.lms_digests.debounce = 0
        yield client


def state_of(client: TestClient) -> Any:
    return client.app.state  # type: ignore[attr-defined]


def call(client: TestClient, fn: Any, *args: Any) -> Any:
    portal: Any = client.portal
    return portal.call(fn, *args)


def run_import(client: TestClient, items: list[dict[str, Any]]) -> str:
    async def go() -> str:
        async with state_of(client).sessionmaker() as s:
            await services.import_lms(
                s,
                account_id="42",
                courses=[{"id": "7", "name": "알고리즘"}],
                items=items,
            )
            channel = await s.scalar(select(Channel).where(Channel.name == "알고리즘"))
            assert channel is not None
            return channel.id

    return call(client, go)


def digest(client: TestClient, channel: str) -> dict[str, Any]:
    response = client.get(f"/api/v1/channels/{channel}/lms-digest")
    assert response.status_code == 200, response.text
    return response.json()


def settle(client: TestClient) -> None:
    call(client, state_of(client).lms_digests.wait)


def test_items_at_once_digest_in_the_background(app: TestClient, model: FakeText) -> None:
    channel = run_import(app, [NOTICE, ASSIGNMENT, ACTIVITY])
    settle(app)  # the import's new messages and task nudged it already
    assert len(model.prompts) == 1
    system, user = model.prompts[0]
    assert "최근 7일" in system
    assert "[공지] 중간고사 안내" in user and "[과제] 과제 3" in user
    assert "마감 2026-12-08 23:59" in user  # local time
    assert "공지 등록됨" not in user  # the activity stream repeats the notice

    body = digest(app, channel)
    assert body["state"] == "ready" and body["stale"] is False
    assert body["digest"].startswith("- 12/10 중간고사")
    assert [i["label"] for i in body["items"]] == ["과제", "공지"] or [
        i["label"] for i in body["items"]
    ] == ["공지", "과제"]
    assert all(i["kind"] != "activity" for i in body["items"])

    settle(app)
    digest(app, channel)
    assert len(model.prompts) == 1  # unchanged items: no second model call


def test_new_items_make_it_stale_until_rewritten(app: TestClient, model: FakeText) -> None:
    channel = run_import(app, [NOTICE])
    settle(app)
    first = digest(app, channel)["digest"]
    model.reply = "- 새 내용"
    state_of(app).lms_digests.debounce = 60  # the import's nudge has not fired yet
    run_import(app, [NOTICE, ASSIGNMENT])
    body = digest(app, channel)  # opened meanwhile: the old digest at once, marked stale
    assert (body["digest"], body["stale"], body["state"]) == (first, True, "pending")
    assert len(body["items"]) == 2
    settle(app)  # the request wrote it without waiting for the debounce
    body = digest(app, channel)
    assert (body["digest"], body["stale"], body["state"]) == ("- 새 내용", False, "ready")


def test_older_items_fill_a_quiet_week_and_no_items_hide_the_banner(
    app: TestClient, model: FakeText
) -> None:
    channel = run_import(app, [NOTICE, ASSIGNMENT])
    settle(app)

    async def age() -> None:
        old = datetime.now(UTC) - timedelta(days=8)
        async with state_of(app).sessionmaker() as s:
            await s.execute(update(LmsNotice).values(posted_at=old))
            await s.execute(update(Message).values(created_at=old))
            await s.execute(update(Task).values(created_at=old))
            await s.commit()

    call(app, age)
    body = digest(app, channel)  # nothing this week: the latest ones still show
    assert (len(body["items"]), body["recent_count"], body["days"]) == (2, 0, 7)
    personal = app.get("/api/v1/channels").json()["channels"][0]["id"]
    assert digest(app, personal) == {
        "channel_id": personal,
        "items": [],
        "days": 7,
        "recent_count": 0,
        "digest": None,
        "state": "empty",
        "stale": False,
        "generated_at": None,
    }
    assert app.get("/api/v1/channels/nope/lms-digest").status_code == 404


def notices(count: int, *, days_ago: float, start: int = 0) -> list[dict[str, Any]]:
    when = datetime.now(UTC) - timedelta(days=days_ago)
    return [
        NOTICE
        | {
            "id": str(100 + start + n),
            "title": f"공지 {start + n}",
            "url": f"https://lms.example/a/{start + n}",
            "posted_at": when - timedelta(minutes=n),
        }
        for n in range(count)
    ]


def test_selection_is_the_week_or_at_least_ten(app: TestClient) -> None:
    # 3 this week and 12 older: the 3, then the 7 newest older ones.
    channel = run_import(app, notices(3, days_ago=1) + notices(12, days_ago=20, start=3))
    body = digest(app, channel)
    titles = [i["title"] for i in body["items"]]
    assert (len(titles), body["recent_count"]) == (10, 3)
    assert titles == [f"공지 {n}" for n in range(10)]  # newest first


def test_a_busy_week_is_shown_whole(app: TestClient) -> None:
    channel = run_import(app, notices(12, days_ago=1) + notices(5, days_ago=20, start=12))
    body = digest(app, channel)
    assert (len(body["items"]), body["recent_count"]) == (12, 12)  # none of the older
    channel = run_import(app, notices(lms_digest.MAX_ITEMS + 5, days_ago=1, start=50))
    assert len(digest(app, channel)["items"]) == lms_digest.MAX_ITEMS  # prompt stays small


def test_without_a_model_the_items_still_show(app: TestClient) -> None:
    state_of(app).lms_digests._text_model = lambda: None  # pyright: ignore[reportPrivateUsage]
    channel = run_import(app, [NOTICE])
    settle(app)
    body = digest(app, channel)
    assert (body["state"], body["digest"], len(body["items"])) == ("unavailable", None, 1)


def test_a_failing_model_is_retried_later(app: TestClient, model: FakeText) -> None:
    model.reply = RuntimeError("down")
    channel = run_import(app, [NOTICE])
    settle(app)
    assert digest(app, channel)["state"] == "failed"
    settle(app)
    assert len(model.prompts) == 1  # not again at once

    async def later() -> None:
        async with state_of(app).sessionmaker() as s:
            past = datetime.now(UTC) - lms_digest.RETRY_FAILED - timedelta(minutes=1)
            await s.execute(update(LmsDigest).values(updated_at=past))
            await s.commit()

    call(app, later)
    model.reply = "- 이제 됨"
    assert digest(app, channel)["state"] == "pending"
    settle(app)
    assert digest(app, channel)["digest"] == "- 이제 됨"


def test_needs_digest_rules() -> None:
    now = datetime.now(UTC)
    row = LmsDigest(channel_id="c", source_key="k", state="ready", digest="- x")
    row.updated_at = now
    assert lms_digest.needs_digest(None, "k", now, True)
    assert lms_digest.needs_digest(row, "other", now, True)
    assert not lms_digest.needs_digest(row, "k", now, True)
    row.state = "unavailable"
    assert lms_digest.needs_digest(row, "k", now, True)  # a model was set up since
    assert not lms_digest.needs_digest(row, "k", now, False)
    row.state = "failed"
    assert not lms_digest.needs_digest(row, "k", now, True)
    assert lms_digest.needs_digest(row, "k", now + lms_digest.RETRY_FAILED, True)


def set_min_chars(client: TestClient, value: int) -> None:
    async def go() -> None:
        async with state_of(client).sessionmaker() as s:
            await services.set_lms_summary_min_chars(s, value, "user")
            await s.commit()

    call(client, go)


def test_a_body_only_correction_rewrites_the_digest(app: TestClient, model: FakeText) -> None:
    channel = run_import(app, [NOTICE])
    settle(app)
    assert len(model.prompts) == 1
    model.reply = "- 12/10 중간고사 (202호)"
    run_import(app, [NOTICE | {"text": "중간고사는 12월 10일 공학관 202호로 바뀌었어요."}])
    settle(app)  # the import's lms_notice update nudged it: same title and date
    assert len(model.prompts) == 2 and "202호" in model.prompts[1][1]
    body = digest(app, channel)
    assert body["digest"] == "- 12/10 중간고사 (202호)"
    assert (body["state"], body["stale"]) == ("ready", False)


def test_digest_key_follows_the_body() -> None:
    when = datetime(2026, 12, 1, tzinfo=UTC)
    item = lms_digest.DigestItem("m", "announcement", "t", "", when, None, "101호", None)
    fixed = lms_digest.DigestItem("m", "announcement", "t", "", when, None, "202호", None)
    summarized = lms_digest.DigestItem("m", "announcement", "t", "", when, None, "101호", "- x")
    assert lms_digest.source_key([item]) != lms_digest.source_key([fixed])
    assert lms_digest.source_key([item]) == lms_digest.source_key([summarized])


def test_ai_summaries_off_means_no_model_call(app: TestClient, model: FakeText) -> None:
    set_min_chars(app, 0)  # Settings > LMS: AI summaries off
    channel = run_import(app, [NOTICE, ASSIGNMENT])
    settle(app)
    body = digest(app, channel)
    settle(app)
    assert model.prompts == []  # nothing sent to any model, local or remote
    assert (body["state"], body["digest"], len(body["items"])) == ("off", None, 2)

    set_min_chars(app, 300)  # back on: written on the next look
    assert digest(app, channel)["state"] == "pending"
    settle(app)
    assert len(model.prompts) == 1 and digest(app, channel)["state"] == "ready"


def test_a_digest_written_before_turning_summaries_off_is_hidden(
    app: TestClient, model: FakeText
) -> None:
    channel = run_import(app, [NOTICE])
    settle(app)
    set_min_chars(app, 0)
    body = digest(app, channel)
    assert (body["state"], body["digest"]) == ("off", None)
    run_import(app, [NOTICE, ASSIGNMENT])  # new items while off
    settle(app)
    assert len(model.prompts) == 1


def test_which_changes_nudge_the_digest(app: TestClient) -> None:
    digests = state_of(app).lms_digests
    nudged: list[str] = []
    digests.nudge = nudged.append

    def change(type_: str, kind: str, **obj: Any) -> None:
        digests.on_change(type_, {"object_type": kind, "object": obj})

    change("message.created", "message", channel_id="a")
    change("object.updated", "message", channel_id="b", author_type="system")  # an LMS card
    change("object.updated", "message", channel_id="c", author_type="agent")  # a chat answer
    change("object.updated", "task", channel_id="d")  # an assignment's due date
    change("object.deleted", "task", channel_id="e")
    change("object.updated", "event", channel_id="f")
    assert nudged == ["a", "b", "d"]

    async def notice_fixed() -> set[str]:  # resolved to its channel later
        digests.debounce = 60
        change("object.updated", "lms_notice", message_id="m1")
        return set(digests._pending_messages)  # pyright: ignore[reportPrivateUsage]

    assert call(app, notice_fixed) == {"m1"}
