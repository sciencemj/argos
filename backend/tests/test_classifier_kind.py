"""Upgrading a classifier Argos never recorded as a decision model or not (.env, or
saved before it did): the app finds out at start, without the user picking again."""

import asyncio
import dataclasses
import json
from typing import Any, cast

import httpx2
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from argos import api, classifier, providers, services
from argos.config import Settings
from argos.main import create_app
from argos.summarizer import OpenAISummarizer

# The real probe, before conftest's autouse fake replaces it for every test.
real_probe = classifier.probe_decision


def probe_says(monkeypatch: pytest.MonkeyPatch, answer: bool | None) -> list[str]:
    asked: list[str] = []

    async def probe(settings: Settings) -> bool | None:
        asked.append(settings.classifier_model)
        return answer

    monkeypatch.setattr(classifier, "probe_decision", probe)
    return asked


def run(client: TestClient, coro: Any) -> Any:
    return cast(Any, client).portal.call(lambda: coro)


def state(client: TestClient) -> Any:
    return cast(FastAPI, client.app).state


def saved_before(settings: Settings, *, decided: bool | None = None, **values: Any) -> None:
    """A database from before Argos recorded classifier_decision, or (`decided`) one
    with the answer recorded for the classifier as it is configured there."""
    with TestClient(create_app(settings)) as client:

        async def write() -> None:
            if decided is not None:
                now = state(client).settings.model_copy(
                    update={"classifier_model": values["classifier_model"]}
                )
                target = classifier.classifier_target(now)
                values["classifier_decision"] = classifier.decision_record(decided, target)
            async with state(client).sessionmaker() as session:
                for key, value in values.items():
                    await services.set_setting_quietly(session, key, value)

        run(client, write())


def overrides(client: TestClient) -> dict[str, Any]:
    async def read() -> dict[str, Any]:
        async with state(client).sessionmaker() as session:
            return await services.get_settings_overrides(session)

    return run(client, read())


def test_saved_tev1_without_title_model_never_summarizes(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    saved_before(settings, classifier_model="tev1:4b")
    asked = probe_says(monkeypatch, True)
    with TestClient(create_app(settings)) as client:
        assert asked == ["tev1:4b"]
        assert state(client).settings.classifier_decision is True
        assert state(client).summarizer is None
        record = overrides(client)["classifier_decision"]  # kept with the model and server
        assert record["decision"] is True
        assert record["target"] == list(classifier.classifier_target(state(client).settings))
    asked.clear()
    with TestClient(create_app(settings)) as client:  # known now: not asked again
        assert asked == []
        assert state(client).summarizer is None


def test_saved_chat_model_ignores_a_stale_title_model(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    saved_before(settings, classifier_model="qwen3.5:9b", classifier_title_model="old:1b")
    probe_says(monkeypatch, False)
    with TestClient(create_app(settings)) as client:
        built = state(client).summarizer
        assert isinstance(built, OpenAISummarizer) and built.model == "qwen3.5:9b"


def test_saved_tev1_with_title_model_summarizes_with_it(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    saved_before(settings, classifier_model="tev1:4b", classifier_title_model="qwen3.5:9b")
    probe_says(monkeypatch, True)
    with TestClient(create_app(settings)) as client:
        built = state(client).summarizer
        assert isinstance(built, OpenAISummarizer) and built.model == "qwen3.5:9b"


def test_env_decision_model_is_known_for_this_run_only(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    probe_says(monkeypatch, True)
    env = settings.model_copy(update={"classifier_model": "tev1:4b"})
    with TestClient(create_app(env)) as client:
        assert state(client).summarizer is None
        assert state(client).settings.classifier_decision is True
        # .env may name another model next time: nothing written to the database.
        assert "classifier_decision" not in overrides(client)


def test_ollama_down_at_start_summaries_wait_then_settle(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    saved_before(settings, classifier_model="qwen3.5:9b", classifier_title_model="old:1b")
    probe_says(monkeypatch, None)
    with TestClient(create_app(settings)) as client:
        assert state(client).summarizer is None  # not known: nothing summarized
        assert state(client).classifier_kind is not None  # asks again later
        probe_says(monkeypatch, False)  # Ollama is up now
        assert run(client, api.settle_classifier_kind(state(client))) is True
        built = state(client).summarizer
        assert isinstance(built, OpenAISummarizer) and built.model == "qwen3.5:9b"
        assert state(client).runner.settings.classifier_decision is False


def probe_by_address(monkeypatch: pytest.MonkeyPatch, answers: dict[str, bool]) -> list[str]:
    """Each server knows its own models: the answer depends on the address asked."""
    asked: list[str] = []

    async def probe(settings: Settings) -> bool | None:
        base_url = classifier.classifier_endpoint(settings)[0]
        asked.append(base_url)
        return answers.get(base_url)

    monkeypatch.setattr(classifier, "probe_decision", probe)
    return asked


def test_editing_the_connection_address_asks_the_new_server(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    saved_before(settings, classifier_model="same:4b", decided=True)
    asked = probe_by_address(monkeypatch, {"http://new.test:11434/v1": False})
    with TestClient(create_app(settings)) as client:
        assert asked == []  # recorded: not asked at start
        assert state(client).summarizer is None  # a decision model on the old server
        home = providers.classifier_provider(state(client).settings).id
        r = client.patch(f"/api/v1/providers/{home}", json={"base_url": "http://new.test:11434"})
        assert r.status_code == 200, r.text
        run(client, asyncio.wait_for(state(client).classifier_kind, 5))
        assert asked == ["http://new.test:11434/v1"]
        assert state(client).settings.classifier_decision is False
        record = overrides(client)["classifier_decision"]
        assert (record["decision"], record["target"][2]) == (False, "http://new.test:11434/v1")
        built = state(client).summarizer
        assert isinstance(built, OpenAISummarizer) and built.model == "same:4b"


def test_an_answer_from_the_old_address_is_not_recorded(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    saved_before(settings, classifier_model="same:4b")
    probe_says(monkeypatch, None)
    with TestClient(create_app(settings)) as client:
        app = state(client)

        async def old_server_answers(config: Settings) -> bool | None:
            # While the old server is asked, the connection's address is edited.
            moved = [
                dataclasses.replace(p, base_url="http://new.test:11434/v1")
                for p in app.settings.model_providers
            ]
            app.settings = app.settings.model_copy(update={"model_providers": tuple(moved)})
            return True

        monkeypatch.setattr(classifier, "probe_decision", old_server_answers)
        assert run(client, api.settle_classifier_kind(app)) is False  # ask again
        assert app.settings.classifier_decision is None
        assert "classifier_decision" not in overrides(client)
        assert app.summarizer is None


def test_an_untagged_answer_from_an_earlier_build_is_asked_again(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    saved_before(settings, classifier_model="tev1:4b", classifier_decision=False)
    asked = probe_says(monkeypatch, True)
    with TestClient(create_app(settings)) as client:
        assert asked == ["tev1:4b"]  # a bare answer says nothing about which server
        assert state(client).settings.classifier_decision is True
        assert state(client).summarizer is None


def test_an_answer_about_an_old_address_is_dropped_at_start(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The app stopped after a connection edit was saved but before the answer about
    the old server was dropped: the next start does not trust it."""
    saved_before(settings, classifier_model="same:4b", decided=True)
    with TestClient(create_app(settings)) as client:

        async def move() -> None:  # the edit itself, nothing after it
            async with state(client).sessionmaker() as session:
                home = providers.classifier_provider(state(client).settings).id
                await services.update_provider(
                    session, home, {"base_url": "http://new.test:11434"}, "user"
                )

        run(client, move())
    asked = probe_by_address(monkeypatch, {"http://new.test:11434/v1": False})
    with TestClient(create_app(settings)) as client:
        assert asked == ["http://new.test:11434/v1"]
        assert state(client).settings.classifier_decision is False
        record = overrides(client)["classifier_decision"]
        assert record["target"][2] == "http://new.test:11434/v1"
        built = state(client).summarizer
        assert isinstance(built, OpenAISummarizer) and built.model == "same:4b"


def test_a_save_answered_by_the_old_server_is_not_trusted_after_an_edit(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Saving the classifier asks the old server; the connection's address is edited
    before the save is written. The save's answer is about the old server."""
    asked = probe_by_address(monkeypatch, {"http://new.test:11434/v1": False})
    with TestClient(create_app(settings)) as client:
        app = state(client)
        home = providers.classifier_provider(app.settings).id

        async def old_server_lists(config: Settings, *, decision: bool = False) -> list[Any]:
            async with app.sessionmaker() as session:  # the edit lands meanwhile
                await services.update_provider(
                    session, home, {"base_url": "http://new.test:11434"}, "user"
                )
                loaded = await providers.load_providers(session, app.provider_keychain)
                app.base_settings = providers.with_providers(app.base_settings, loaded)
                found = await services.get_settings_overrides(session)
                app.settings = classifier.apply_overrides(app.base_settings, found)
            return [classifier.OllamaModel("same:4b", False, None, decision=True)]

        monkeypatch.setattr(classifier, "list_ollama_models", old_server_lists)
        r = client.put("/api/v1/settings/classifier", json={"model": "same:4b"})
        assert r.status_code == 200, r.text
        run(client, asyncio.wait_for(app.classifier_kind, 5))
        assert asked == ["http://new.test:11434/v1"]  # the new server decides
        assert app.settings.classifier_decision is False
        record = overrides(client)["classifier_decision"]
        assert record["target"][2] == "http://new.test:11434/v1"
        built = app.summarizer
        assert isinstance(built, OpenAISummarizer) and built.model == "same:4b"


def test_a_chat_answer_from_the_old_server_keeps_the_title_model(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The old server calls the model a chat model while the address is edited to a
    server where it is a decision model: the title model it needs is not cleared."""
    saved_before(
        settings, classifier_model="same:4b", classifier_title_model="writer:9b", decided=True
    )
    asked = probe_by_address(monkeypatch, {"http://new.test:11434/v1": True})
    with TestClient(create_app(settings)) as client:
        app = state(client)
        home = providers.classifier_provider(app.settings).id

        async def old_server_lists(config: Settings, *, decision: bool = False) -> list[Any]:
            async with app.sessionmaker() as session:  # the edit lands meanwhile
                await services.update_provider(
                    session, home, {"base_url": "http://new.test:11434"}, "user"
                )
                loaded = await providers.load_providers(session, app.provider_keychain)
                app.base_settings = providers.with_providers(app.base_settings, loaded)
                found = await services.get_settings_overrides(session)
                app.settings = classifier.apply_overrides(app.base_settings, found)
            return [classifier.OllamaModel("same:4b", False, None, decision=False)]

        monkeypatch.setattr(classifier, "list_ollama_models", old_server_lists)
        r = client.put("/api/v1/settings/classifier", json={"model": "same:4b"})
        assert r.status_code == 200, r.text
        assert r.json()["title_model"] == "writer:9b"
        run(client, asyncio.wait_for(app.classifier_kind, 5))
        assert asked == ["http://new.test:11434/v1"]
        assert app.settings.classifier_decision is True
        assert overrides(client)["classifier_title_model"] == "writer:9b"
        built = app.summarizer
        assert isinstance(built, OpenAISummarizer) and built.model == "writer:9b"


def test_a_connection_edit_waits_for_a_save_in_progress(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An edit sent while the save writes its settings (after the save checked where
    the classifier is) lands only after the save: never between its check and writes."""
    saved_before(
        settings, classifier_model="same:4b", classifier_title_model="writer:9b", decided=False
    )
    asked = probe_by_address(monkeypatch, {"http://new.test:11434/v1": True})
    with TestClient(create_app(settings)) as client:
        app = state(client)
        fastapi_app = cast(FastAPI, client.app)
        home = providers.classifier_provider(app.settings).id
        order: list[str] = []
        edits: list[asyncio.Task[Any]] = []

        async def old_server_lists(config: Settings, *, decision: bool = False) -> list[Any]:
            return [classifier.OllamaModel("same:4b", False, None, decision=False)]

        real_set, real_update = services.set_setting, services.update_provider

        async def set_setting(session: Any, key: str, value: Any, actor: str) -> Any:
            order.append(key)
            if key == "classifier_model" and not edits:
                http = httpx2.AsyncClient(
                    transport=httpx2.ASGITransport(app=fastapi_app), base_url="http://testserver"
                )
                edits.append(
                    asyncio.create_task(
                        http.patch(
                            f"/api/v1/providers/{home}", json={"base_url": "http://new.test:11434"}
                        )
                    )
                )
                await asyncio.sleep(0.2)  # time enough for the edit, were it not held
            return await real_set(session, key, value, actor)

        async def update_provider(session: Any, *args: Any) -> Any:
            order.append("provider")
            return await real_update(session, *args)

        monkeypatch.setattr(classifier, "list_ollama_models", old_server_lists)
        monkeypatch.setattr(services, "set_setting", set_setting)
        monkeypatch.setattr(services, "update_provider", update_provider)
        r = client.put("/api/v1/settings/classifier", json={"model": "same:4b"})
        assert r.status_code == 200, r.text
        edit = run(client, asyncio.wait_for(edits[0], 5))
        assert edit.status_code == 200, edit.text
        assert order.index("provider") > order.index("classifier_decision")  # after the save
        # Then the edit moved the classifier: the new server is asked.
        run(client, asyncio.wait_for(app.classifier_kind, 5))
        assert asked == ["http://new.test:11434/v1"]
        assert app.settings.classifier_decision is True
        assert overrides(client)["classifier_decision"]["target"][2] == "http://new.test:11434/v1"


async def test_probe_asks_ollama_for_capabilities(monkeypatch: pytest.MonkeyPatch) -> None:
    replies = {"tev1:4b": ["decision"], "qwen3.5:9b": ["completion", "tools"]}
    seen: list[str] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(str(request.url))
        caps = replies.get(json.loads(request.content)["model"])
        if caps is None:
            return httpx2.Response(404, json={"error": "not found"})
        return httpx2.Response(200, json={"capabilities": caps})

    real = httpx2.AsyncClient
    monkeypatch.setattr(
        classifier.httpx2,
        "AsyncClient",
        lambda **kw: real(transport=httpx2.MockTransport(handler), **kw),  # pyright: ignore
    )
    base = Settings(_env_file=None, classifier_base_url="http://ollama.test/v1")  # pyright: ignore[reportCallIssue]

    async def ask(model: str, **changes: str) -> bool | None:
        return await real_probe(base.model_copy(update={"classifier_model": model, **changes}))

    assert await ask("tev1:4b") is True
    assert await ask("qwen3.5:9b") is False
    assert await ask("gone:1b") is None  # not installed: cannot tell
    assert await ask("") is None
    assert seen[0] == "http://ollama.test/api/show"
    assert await ask("m", classifier_provider="hermes") is False
    assert await ask("tev1-0.8b", classifier_provider="mlx") is True
    assert await ask("qwen3.5-2b", classifier_provider="mlx") is False
