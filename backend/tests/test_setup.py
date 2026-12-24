"""First-run setup: reading v0.3's settings (never writing them) and removing only the
deadlines v0.3 pushed that this version has pushed again."""

import asyncio
import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_caldav import HOME, FakeCalDAV, vevent

from argos import legacy
from argos.caldav_sync import RemoteCalendar
from argos.config import Settings
from argos.main import create_app
from argos.models import SourceLink, utcnow

API = "/api/v1"


def make_legacy(settings: Settings, links: list[tuple[str, str, str, str]] | None = None) -> None:
    """A minimal v0.3 database. `links`: (task id, title, course id, assignment id)."""
    due = (utcnow() + timedelta(days=3)).strftime("%Y-%m-%d %H:%M:%S.%f")
    values = {
        "icloud_username": "me@example.com",
        "calendar_push_tasks": True,
        "lms_canvas": {"url": "https://lms.example.com", "user": "Me", "account_id": "7"},
        "chat_provider_id": "p1",
        "chat_model": "llama3",
    }
    with closing(sqlite3.connect(settings.data_dir / "argos.db")) as db, db:
        db.executescript(
            "CREATE TABLE channel (id TEXT);"
            "CREATE TABLE app_setting (key TEXT, value JSON);"
            "INSERT INTO app_setting VALUES ('morning_digest_hour', 8);"
            "CREATE TABLE model_provider (id TEXT, name TEXT, kind TEXT, base_url TEXT,"
            " has_api_key INTEGER, created_at TEXT);"
            "CREATE TABLE task (id TEXT, title TEXT, due_at TEXT);"
            "CREATE TABLE source_link (source TEXT, object_type TEXT, object_id TEXT,"
            " external_id TEXT, uid TEXT, container TEXT, container_name TEXT);"
        )
        db.executemany(
            "INSERT INTO app_setting VALUES (?, ?)",
            [(k, json.dumps(v)) for k, v in values.items()],
        )
        db.executemany(
            "INSERT INTO model_provider VALUES (?, ?, ?, ?, ?, ?)",
            [
                ("p1", "집 서버", "ollama", "http://127.0.0.1:11434/v1", 0, "1"),
                ("p2", "Gemini", "google", "https://generativelanguage.googleapis.com", 1, "2"),
            ],
        )
        for task_id, title, course, assignment in links or []:
            key = legacy.lms_key("7", "assignment", course, assignment)
            href = f"{HOME}argos/{task_id}.ics"
            db.execute("INSERT INTO task VALUES (?, ?, ?)", (task_id, title, due))
            db.executemany(
                "INSERT INTO source_link VALUES (?, 'task', ?, ?, ?, ?, 'Argos')",
                [
                    ("learningx", task_id, key, key, None),
                    ("icloud", task_id, href, f"task-{task_id}@argos", f"{HOME}argos/"),
                ],
            )


class Keys:
    def __init__(self, values: dict[tuple[str, str], str]) -> None:
        self.values = values
        self.reads = 0

    async def get(self, service: str, account: str) -> str | None:
        self.reads += 1
        return self.values.get((service, account))


@pytest.fixture
def server() -> FakeCalDAV:
    return FakeCalDAV()


@pytest.fixture
def app(settings: Settings, server: FakeCalDAV) -> Iterator[tuple[Any, TestClient]]:
    application = create_app(settings)
    with TestClient(application) as client:
        module = application.state.connectors.module("caldav")
        module.server_factory = lambda _url, _user, _password: server  # pyright: ignore
        application.state.legacy_keys = Keys(
            {
                (legacy.CALDAV_SERVICE, "me@example.com"): "app-pw",
                (legacy.LMS_SERVICE, "https://lms.example.com"): "lms-token",
                (legacy.PROVIDER_SERVICE, "p2"): "g-key",
            }
        )
        yield application, client


def test_a_new_install_has_nothing_to_import(app: tuple[Any, TestClient]) -> None:
    _, client = app
    body = client.get(f"{API}/setup").json()
    assert body == {"done": False, "legacy": None}
    assert client.put(f"{API}/setup", json={"done": True}).json()["done"] is True


def test_old_settings_are_listed_without_reading_secrets_or_writing(
    app: tuple[Any, TestClient], settings: Settings
) -> None:
    application, client = app
    make_legacy(settings)
    before = (settings.data_dir / "argos.db").read_bytes()
    found = client.get(f"{API}/setup").json()["legacy"]
    assert found["calendar"] == {"username": "me@example.com"}
    assert found["lms"] == {"url": "https://lms.example.com", "user": "Me"}
    assert [(p["name"], p["kind"], p["model_id"]) for p in found["providers"]] == [
        ("집 서버", "ollama", "llama3"),
        ("Gemini", "openai", None),
    ]
    assert application.state.legacy_keys.reads == 0
    assert (settings.data_dir / "argos.db").read_bytes() == before


def test_import_copies_keys_and_leaves_connections_off(
    app: tuple[Any, TestClient], settings: Settings
) -> None:
    application, client = app
    make_legacy(settings)
    body = {
        "calendar": True,
        "lms": True,
        "providers": [{"id": "p1", "model_id": "llama3"}, {"id": "p2", "model_id": "gemini-x"}],
    }
    results = client.post(f"{API}/setup/import", json=body).json()["results"]
    assert [r["ok"] for r in results] == [True, True, True, True]
    connectors = {c["key"]: c for c in client.get(f"{API}/connectors").json()}
    for key in ("caldav", "canvas"):
        assert connectors[key]["has_secret"] and not connectors[key]["enabled"]
    assert connectors["caldav"]["settings"]["username"] == "me@example.com"
    providers = {p["name"]: p for p in client.get(f"{API}/providers").json()}
    assert providers["Gemini"]["base_url"].endswith("/v1beta/openai")
    assert providers["Gemini"]["has_key"] is True
    assert "g-key" in application.state.secrets.values.values()
    # Again: nothing is doubled or overwritten.
    again = client.post(f"{API}/setup/import", json=body).json()["results"]
    assert not any(r["ok"] for r in again)
    assert len(client.get(f"{API}/providers").json()) == 2


def test_a_missing_keychain_item_is_reported(
    app: tuple[Any, TestClient], settings: Settings
) -> None:
    application, client = app
    make_legacy(settings)
    application.state.legacy_keys = Keys({})
    results = client.post(f"{API}/setup/import", json={"calendar": True, "lms": True}).json()
    assert [r["ok"] for r in results["results"]] == [False, False]


def test_a_refused_keychain_prompt_is_just_a_missing_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import keyring
    from keyring.errors import KeyringLocked

    def refuse(_service: str, _account: str) -> str:
        raise KeyringLocked("denied")

    monkeypatch.setattr(keyring, "get_password", refuse)
    assert asyncio.run(legacy.KeyringLegacyKeys().get("s", "a")) is None


def test_only_deadlines_that_were_pushed_again_are_removed(
    app: tuple[Any, TestClient], settings: Settings, server: FakeCalDAV
) -> None:
    application, client = app
    # "old1" has a twin in this version, "old2" (another assignment) does not.
    make_legacy(settings, [("old1", "과제 1", "10", "100"), ("old2", "과제 2", "10", "200")])
    client.post(f"{API}/setup/import", json={"calendar": True})
    cal = server.add_calendar("Argos")
    due = utcnow() + timedelta(days=3)
    for task_id in ("old1", "old2"):
        ics = vevent(f"task-{task_id}@argos", task_id, due - timedelta(minutes=30), due)
        server.store(cal, task_id, ics)
    _twin(application, client, "100", course="10")

    found = client.get(f"{API}/setup/duplicates").json()
    assert [(d["title"], d["calendar"]) for d in found] == [("과제 1", "Argos")]

    other = f"{cal.url}old2.ics"
    removed = client.post(
        f"{API}/setup/duplicates/delete", json={"hrefs": [found[0]["href"], other]}
    )
    assert removed.json() == {"deleted": 1, "kept": 0}
    assert f"{cal.url}old1.ics" not in server.resources and other in server.resources


def test_an_old_deadline_in_a_calendar_that_is_not_argoss_any_more_stays(
    app: tuple[Any, TestClient], settings: Settings, server: FakeCalDAV
) -> None:
    application, client = app
    make_legacy(settings, [("old1", "과제 1", "10", "100")])
    client.post(f"{API}/setup/import", json={"calendar": True})
    cal = server.add_calendar("Argos")
    due = utcnow() + timedelta(days=3)
    ics = vevent("task-old1@argos", "old1", due - timedelta(minutes=30), due)
    href = server.store(cal, "old1", ics)
    _twin(application, client, "100", course="10")
    server.calendars_[cal.url] = RemoteCalendar(cal.url, "가족")

    async def unlink() -> None:  # nor did this version ever write there
        async with application.state.sessionmaker() as session:
            for link in await session.scalars(select(SourceLink)):
                link.read_only = True
            await session.commit()

    client.portal.call(unlink)  # pyright: ignore[reportOptionalMemberAccess]
    removed = client.post(f"{API}/setup/duplicates/delete", json={"hrefs": [href]})
    assert removed.json() == {"deleted": 0, "kept": 1} and href in server.resources


def test_a_twin_not_yet_in_the_calendar_keeps_the_old_deadline(
    app: tuple[Any, TestClient], settings: Settings, server: FakeCalDAV
) -> None:
    application, client = app
    make_legacy(settings, [("old1", "과제 1", "10", "100")])
    client.post(f"{API}/setup/import", json={"calendar": True})
    cal = server.add_calendar("Argos")
    due = utcnow() + timedelta(days=3)
    server.store(cal, "old1", vevent("task-old1@argos", "x", due - timedelta(minutes=30), due))
    _twin(application, client, "100", course="10", pushed=False)
    assert client.get(f"{API}/setup/duplicates").json() == []


def _twin(
    application: Any, client: TestClient, assignment: str, *, course: str, pushed: bool = True
) -> None:
    """The task this version's LMS sync made for the same assignment."""

    async def add() -> None:
        async with application.state.sessionmaker() as session:
            rows = [("canvas", f"assignment:{assignment}", course)]
            if pushed:
                rows.append(("icloud", f"{HOME}argos/new.ics", f"{HOME}argos/"))
            for source, external_id, container in rows:
                session.add(
                    SourceLink(
                        object_type="task",
                        object_id="new-task",
                        source=source,
                        external_id=external_id,
                        container=container,
                    )
                )
            await session.commit()

    client.portal.call(add)  # pyright: ignore[reportOptionalMemberAccess]
