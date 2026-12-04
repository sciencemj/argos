"""Dreaming (dreaming.py, v0.3): a background pass reads the week, asks the model for a
few ideas as JSON and saves the new ones as Today proposals; accepting one hands back
the prompt for the #today chat."""

import asyncio
import json
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from argos import dreaming, providers, services, today_companion
from argos.config import Settings
from argos.db import make_engine, make_sessionmaker
from argos.main import create_app
from argos.models import DreamSuggestion

TZ = ZoneInfo("Asia/Seoul")
NOW = datetime(2026, 12, 4, 9, 40, tzinfo=TZ).astimezone(UTC)

IDEA = {
    "kind": "prep",
    "title": "기계학습 중간고사 범위 정리하기",
    "reason": "다음 주 화요일 시험인데 아직 정리한 노트가 없어요.",
    "channel": "운영체제",
    "action_label": "정리 시작",
    "prompt": "기계학습 중간고사 범위를 장별로 정리해 줘.",
}


def reply(*ideas: dict[str, Any]) -> str:
    return json.dumps({"suggestions": list(ideas)}, ensure_ascii=False)


class FakeText:
    def __init__(self, answer: str | Exception = "") -> None:
        self.answer = answer
        self.calls: list[tuple[str, str]] = []
        self.gate: asyncio.Event | None = None
        self.called = asyncio.Event()

    async def complete(self, system: str, user: str, *, max_tokens: int) -> str:
        self.calls.append((system, user))
        self.called.set()
        if self.gate is not None:
            await self.gate.wait()
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.fixture
async def maker(settings: Settings) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = make_engine(settings.db_url)
    yield make_sessionmaker(engine)
    await engine.dispose()


def dreamer(
    maker: async_sessionmaker[AsyncSession], settings: Settings, model: FakeText | None
) -> dreaming.Dreamer:
    return dreaming.Dreamer(maker, lambda _s: model, lambda: settings, lambda: NOW)


async def rows(maker: async_sessionmaker[AsyncSession]) -> list[DreamSuggestion]:
    async with maker() as s:
        return list((await s.scalars(select(DreamSuggestion))).all())


# --- parsing ------------------------------------------------------------------------------


def test_parse_takes_fenced_json_skips_bad_items_and_caps_at_three() -> None:
    bad = IDEA | {"kind": "nap"}
    many = [IDEA | {"title": f"아이디어 {i}"} for i in range(5)]
    content = "여기 있어요:\n```json\n" + reply(bad, {"title": 3}, *many) + "\n```"
    ideas = dreaming.parse_ideas(content)
    assert [i.title for i in ideas] == ["아이디어 0", "아이디어 1", "아이디어 2"]
    assert dreaming.parse_ideas(json.dumps([IDEA]))[0].kind == "prep"  # a bare list too
    assert dreaming.parse_ideas(reply()) == []
    with pytest.raises(ValueError):
        dreaming.parse_ideas("오늘은 제안할 게 없어요")


def test_fingerprint_ignores_case_spacing_and_punctuation() -> None:
    assert dreaming.fingerprint("prep", "Read  ch.3!") == dreaming.fingerprint("prep", "read ch 3")
    assert dreaming.fingerprint("prep", "a") != dreaming.fingerprint("focus", "a")


# --- passes -------------------------------------------------------------------------------


async def test_a_pass_saves_new_ideas_with_context_and_channel(
    maker: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    async with maker() as s:
        area = await services.create_area(s, name="학업", actor="user")
        channel = await services.create_channel(s, name="운영체제", area_id=area.id, actor="user")
        await services.create_task(
            s, channel_id=channel.id, title="과제 3", due_at=NOW + timedelta(days=1), actor="user"
        )
        await services.remember(
            s, services.MAIN_MEMORY, "과제는 마감 전날 밤에 시작하는 편", "user"
        )
    model = FakeText(reply(IDEA, IDEA | {"title": "  ", "kind": "focus"}))
    assert await dreamer(maker, settings, model).dream() == 1
    system, context = model.calls[0]
    assert "JSON" in system
    for line in ("과제 3", "[운영체제]", "과제는 마감 전날 밤에", "Already suggested"):
        assert line in context
    [row] = await rows(maker)
    assert (row.title, row.channel_id, row.status) == (IDEA["title"], channel.id, "pending")
    assert row.expires_at == NOW + dreaming.TTL


async def test_dismissed_and_open_ideas_are_not_offered_again(
    maker: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    model = FakeText(reply(IDEA))
    worker = dreamer(maker, settings, model)
    assert await worker.dream() == 1
    assert await worker.dream() == 0  # still open
    [row] = await rows(maker)
    async with maker() as s:
        await services.settle_dream_suggestion(s, row.id, "dismissed", "user")
    model.answer = reply(IDEA | {"title": "기계학습 중간고사 범위, 정리하기!"})
    assert await worker.dream() == 0  # same idea in other words
    assert "(dismissed) 기계학습 중간고사 범위 정리하기" in model.calls[-1][1]


async def test_no_model_down_model_or_prose_saves_nothing(
    maker: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    assert await dreamer(maker, settings, None).dream() == 0
    assert await dreamer(maker, settings, FakeText(RuntimeError("down"))).dream() == 0
    assert await dreamer(maker, settings, FakeText("제안 없음")).dream() == 0
    assert await rows(maker) == []


async def test_concurrent_triggers_share_one_pass(
    maker: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    model = FakeText(reply(IDEA))
    model.gate = asyncio.Event()
    worker = dreamer(maker, settings, model)
    first = asyncio.create_task(worker.dream())
    second = asyncio.create_task(worker.dream())
    await asyncio.wait_for(model.called.wait(), timeout=2)
    model.gate.set()
    assert await asyncio.gather(first, second) == [1, 1]
    assert len(model.calls) == 1


async def local(_settings: Settings) -> bool:
    return True


async def test_the_loop_runs_when_due_and_stop_cancels_a_running_pass(
    maker: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    model = FakeText(reply(IDEA))
    model.gate = asyncio.Event()  # the model never answers: stop must still return
    clock = [NOW]
    worker = dreaming.Dreamer(
        maker,
        lambda _s: model,
        lambda: settings.model_copy(update={"dream_interval_hours": 4}),
        lambda: clock[0],
        local=local,
    )
    # First start: no pass yet, the clock starts; one interval later a pass is due.
    assert not await worker._due()  # pyright: ignore[reportPrivateUsage]
    assert model.calls == []
    clock[0] = NOW + timedelta(hours=4)
    worker.tick = 0.01
    worker.start()
    await asyncio.wait_for(model.called.wait(), timeout=2)
    await asyncio.wait_for(worker.stop(), timeout=2)
    await worker.stop()  # twice is fine
    assert await rows(maker) == []

    off = dreamer(maker, settings, model)  # dream_interval_hours=0 in tests
    assert not await off._due()  # pyright: ignore[reportPrivateUsage]


async def test_stop_cancels_and_awaits_a_manual_pass(
    maker: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    model = FakeText(reply(IDEA))
    model.gate = asyncio.Event()
    worker = dreamer(maker, settings, model)
    request = asyncio.create_task(worker.dream())  # "새로 생각해보기" mid-flight
    await asyncio.wait_for(model.called.wait(), timeout=2)
    await asyncio.wait_for(worker.stop(), timeout=2)
    assert not worker._active  # pyright: ignore[reportPrivateUsage]
    await asyncio.gather(request, return_exceptions=True)
    model.gate.set()  # too late: the pass is gone
    await asyncio.sleep(0)
    assert await rows(maker) == []
    assert await worker.dream() == 0  # stopped: no new pass starts
    assert len(model.calls) == 1


async def test_cloud_writers_never_get_automatic_passes(
    maker: async_sessionmaker[AsyncSession], settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    hosts: dict[str, str | None] = {"m": None}

    async def remote_host(_p: providers.ProviderConfig, model: str) -> str | None:
        return hosts.get(model, "ollama.com")

    monkeypatch.setattr(providers, "remote_host", remote_host)

    def provider(locality: providers.Locality) -> None:
        p = providers.ProviderConfig("p", "Ollama", "ollama", "http://x/v1", None, locality, True)

        def resolve(_settings: Settings) -> providers.ProviderConfig:
            return p

        monkeypatch.setattr(providers, "classifier_provider", resolve)

    def using(kind: str, model: str = "m") -> Settings:
        return settings.model_copy(
            update={
                "classifier_provider": kind,
                "classifier_model": model,
                "classifier_decision": False,
            }
        )

    provider("device")
    assert await dreaming.automatic_allowed(using("mlx"))
    assert await dreaming.automatic_allowed(using("ollama"))
    provider("network")
    assert await dreaming.automatic_allowed(using("ollama"))
    assert not await dreaming.automatic_allowed(using("ollama", "gpt-oss:120b-cloud"))
    assert not await dreaming.automatic_allowed(using("ollama", "renamed"))  # remote_host
    assert not await dreaming.automatic_allowed(using("hermes"))
    provider("cloud")
    assert not await dreaming.automatic_allowed(using("ollama"))

    # Due by the clock, but the writer is in the cloud: the automatic pass sends nothing;
    # asking still works.
    model = FakeText(reply(IDEA))
    worker = dreaming.Dreamer(
        maker,
        lambda _s: model,
        lambda: using("ollama").model_copy(update={"dream_interval_hours": 4}),
        lambda: NOW,
    )
    async with maker() as s:
        await services.set_setting_quietly(
            s, dreaming.LAST_RUN, (NOW - timedelta(days=1)).isoformat()
        )
    assert await worker._due()  # pyright: ignore[reportPrivateUsage]
    assert await worker.dream(automatic=True) == 0
    assert model.calls == []
    assert await worker.dream() == 1


async def test_an_automatic_pass_checks_and_uses_one_settings_snapshot(
    maker: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    """The model switches from on-device to a remote writer mid-pass: the pass that was
    checked as local must still build its model from the local settings, and a pass
    checked as remote must not build one at all."""
    local_s = settings.model_copy(update={"classifier_provider": "mlx"})
    remote_s = settings.model_copy(update={"classifier_provider": "hermes"})
    model = FakeText(reply(IDEA))
    built: list[str] = []
    checked: list[str] = []

    def text_model(s: Settings) -> FakeText:
        built.append(s.classifier_provider)
        return model

    async def is_local(s: Settings) -> bool:
        checked.append(s.classifier_provider)
        return s.classifier_provider == "mlx"

    for first, then in ((local_s, remote_s), (remote_s, local_s)):
        calls = iter([first])
        worker = dreaming.Dreamer(
            maker,
            text_model,
            lambda calls=calls, then=then: next(calls, then),
            lambda: NOW,
            local=is_local,
        )
        await worker.dream(automatic=True)
    assert checked == ["mlx", "hermes"]
    assert built == ["mlx"]  # the remote-checked pass built no model
    assert len(model.calls) == 1


def test_a_dreamed_prompt_is_never_a_slash_command() -> None:
    [idea] = dreaming.parse_ideas(reply(IDEA | {"prompt": " /job 노트 정리해 줘"}))
    assert idea.prompt == "job 노트 정리해 줘"
    assert dreaming.parse_ideas(reply(IDEA | {"prompt": "//"})) == []


# --- Today page ---------------------------------------------------------------------------


async def test_open_ideas_are_cards_and_accepting_returns_the_prompt(
    maker: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    await dreamer(maker, settings, FakeText(reply(IDEA, IDEA | {"title": "산책"}))).dream()
    async with maker() as s:
        result = await today_companion.build(s, now=NOW, tz=TZ)
        cards = [c for c in result.suggestions if c.source == "dream"]
        assert len(cards) == 2
        first = next(c for c in cards if c.title.ko == IDEA["title"])
        assert first.kind == "dream" and first.prompt == IDEA["prompt"]
        assert first.options[0].label.ko == "정리 시작"
        prompt = await today_companion.act(
            s,
            first.id,
            action="accept",
            token=first.token,
            option=None,
            language="ko",
            now=NOW,
            tz=TZ,
        )
        assert prompt == IDEA["prompt"]
        other = next(c for c in cards if c is not first)
        assert (
            await today_companion.act(
                s,
                other.id,
                action="dismiss",
                token=other.token,
                option=None,
                language="ko",
                now=NOW,
                tz=TZ,
            )
            is None
        )
        after = await today_companion.build(s, now=NOW, tz=TZ)
        assert not [c for c in after.suggestions if c.source == "dream"]
        later = await today_companion.build(s, now=NOW + timedelta(hours=49), tz=TZ)
        assert not [c for c in later.suggestions if c.source == "dream"]
    assert sorted(r.status for r in await rows(maker)) == ["accepted", "dismissed"]


@pytest.fixture
def app(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as client:
        yield client


def state_of(client: TestClient) -> Any:
    return client.app.state  # type: ignore[attr-defined]


def test_api_dream_now_act_and_settings(app: TestClient) -> None:
    model = FakeText(reply(IDEA))
    worker: dreaming.Dreamer = state_of(app).dreamer

    def text_model(_settings: Settings) -> FakeText:
        return model

    worker._text_model = text_model  # pyright: ignore[reportPrivateUsage]
    assert app.post("/api/v1/today/dream").json() == {"created": 1, "model_ready": True}
    companion = app.get("/api/v1/today/companion").json()
    card = next(c for c in companion["suggestions"] if c["source"] == "dream")
    acted = app.post(
        f"/api/v1/today/suggestions/{card['id']}/act",
        json={"action": "accept", "token": card["token"]},
    )
    assert acted.status_code == 200
    assert acted.json()["prompt"] == IDEA["prompt"]
    again = app.post(
        f"/api/v1/today/suggestions/{card['id']}/act",
        json={"action": "dismiss", "token": card["token"]},
    )
    assert again.status_code == 404  # no longer a card

    assert app.get("/api/v1/today/dream/settings").json() == {
        "interval_hours": 0,
        "model_ready": True,
    }
    saved = app.put("/api/v1/today/dream/settings", json={"interval_hours": 6})
    assert saved.json()["interval_hours"] == 6
    assert app.put("/api/v1/today/dream/settings", json={"interval_hours": -1}).status_code == 422
