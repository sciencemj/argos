import sqlite3
from pathlib import Path
from typing import Any

import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from alembic import command
from argos import config as config_module
from argos.config import Settings
from argos.db import LegacyDatabaseError, refuse_legacy_database
from argos.main import create_app
from argos.ws import origin_allowed

BACKEND = Path(__file__).parents[1]


def test_default_database_is_not_the_v03_one() -> None:
    config = Settings(_env_file=None)  # type: ignore[call-arg]
    assert config.db_file == Path("data/argos-os.db")


def _legacy_db(tmp_path: Path) -> tuple[Path, bytes]:
    """A v0.3-shaped database in rollback-journal mode, and its bytes."""
    db = tmp_path / "argos.db"
    with sqlite3.connect(db) as connection:
        connection.execute("CREATE TABLE channel (id TEXT PRIMARY KEY)")
    return db, db.read_bytes()


def _assert_untouched(db: Path, original: bytes) -> None:
    # journal_mode=WAL would rewrite the header and leave -wal/-shm files next to it.
    assert db.read_bytes() == original
    assert not db.with_name(db.name + "-wal").exists()
    assert not db.with_name(db.name + "-shm").exists()
    with sqlite3.connect(db) as connection:
        assert connection.execute("PRAGMA journal_mode").fetchone() == ("delete",)
    assert _tables(db) == {"channel"}  # nothing was seeded or created


def test_a_v03_database_is_refused_untouched(tmp_path: Path) -> None:
    db, original = _legacy_db(tmp_path)
    config = Settings(_env_file=None, data_dir=tmp_path, db_path=db)  # type: ignore[call-arg]
    with pytest.raises(LegacyDatabaseError, match="v0.3"), TestClient(create_app(config)):
        pass
    _assert_untouched(db, original)


def _alembic(monkeypatch: pytest.MonkeyPatch, db: Path) -> Config:
    # env.py reads argos.config.settings; no ini file, so logging is left alone.
    config = Settings(_env_file=None, db_path=db)  # type: ignore[call-arg]
    monkeypatch.setattr(config_module, "settings", config)
    alembic_config = Config()
    alembic_config.set_main_option("script_location", str(BACKEND / "alembic"))
    return alembic_config


def test_alembic_upgrade_creates_and_records_the_schema(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = tmp_path / "argos-os.db"
    command.upgrade(_alembic(monkeypatch, db), "head")
    with sqlite3.connect(db) as connection:
        version = connection.execute("SELECT version_num FROM alembic_version").fetchall()
    assert version == [("b26c8d5c8c70",)]
    assert {"space", "task", "event_log", "agent_run", "model_provider"} <= _tables(db)
    assert {"source_link", "automation_rule", "push_subscription", "runtime_state"} <= _tables(db)
    assert {"artifact_state", "context_summary"} <= _tables(db)


def test_alembic_refuses_a_v03_database_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db, original = _legacy_db(tmp_path)
    with pytest.raises(LegacyDatabaseError, match="v0.3"):
        command.upgrade(_alembic(monkeypatch, db), "head")
    _assert_untouched(db, original)


def _tables(db: Path) -> set[str]:
    with sqlite3.connect(db) as connection:
        rows = connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        return {r[0] for r in rows}


@pytest.mark.parametrize(
    ("origin", "allowed"),
    [
        (None, True),
        ("http://127.0.0.1:5273", True),
        ("http://localhost:5273", True),
        ("http://[::1]:5273", True),
        ("https://evil.example", False),
        ("http://localhost.evil.example", False),
        # tailscale serve only when configured; a matching Host header proves nothing
        # (DNS rebinding sends Host and Origin of the attacker's name).
        ("https://mac.tail1234.ts.net", False),
        ("null", False),
        ("file://", False),
    ],
)
def test_origin_allowed(origin: str | None, allowed: bool) -> None:
    assert origin_allowed(origin, []) is allowed


def test_configured_origin_is_allowed() -> None:
    ts = "https://mac.tail1234.ts.net"
    assert origin_allowed(ts, [ts])
    assert not origin_allowed("https://other.tail1234.ts.net", [ts])


def test_websocket_ignores_a_matching_host_header(client: TestClient) -> None:
    headers = {"origin": "http://rebind.example:8000", "host": "rebind.example:8000"}
    with (
        pytest.raises(WebSocketDisconnect) as error,
        client.websocket_connect("/ws", headers=headers) as ws,
    ):
        ws.receive_json()
    assert error.value.code == 1008


def test_websocket_rejects_foreign_origin(client: TestClient) -> None:
    with (
        pytest.raises(WebSocketDisconnect) as error,
        client.websocket_connect("/ws", headers={"origin": "https://evil.example"}) as ws,
    ):
        ws.receive_json()
    assert error.value.code == 1008
    with client.websocket_connect("/ws", headers={"origin": "http://127.0.0.1:5273"}):
        pass


def _crashed_wal_db(tmp_path: Path, *, checkpointed: bool, table: str = "channel") -> Path:
    """A v0.3 database as a crash leaves it: WAL mode, with -wal/-shm sidecars holding
    commits not yet checkpointed into the main file. With checkpointed=False even the
    channel table exists only in the WAL."""
    live = tmp_path / "live"
    live.mkdir()
    writer = sqlite3.connect(live / "argos.db")
    writer.execute("PRAGMA journal_mode=WAL")
    if checkpointed:
        writer.execute(f"CREATE TABLE {table} (id TEXT PRIMARY KEY)")
        writer.commit()
        writer.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    writer.execute("PRAGMA wal_autocheckpoint=0")
    writer.execute(f"CREATE TABLE IF NOT EXISTS {table} (id TEXT PRIMARY KEY)")
    writer.executemany(f"INSERT INTO {table} VALUES (?)", [(str(i),) for i in range(50)])
    writer.commit()
    crashed = tmp_path / "crashed"
    crashed.mkdir()
    for name in ("argos.db", "argos.db-wal", "argos.db-shm"):  # copied while still open
        (crashed / name).write_bytes((live / name).read_bytes())
    writer.close()
    assert (crashed / "argos.db-wal").stat().st_size > 0
    return crashed / "argos.db"


def _files(db: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in sorted(db.parent.iterdir())}


@pytest.mark.parametrize("checkpointed", [True, False])
def test_a_crashed_wal_v03_database_keeps_its_sidecars(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, checkpointed: bool
) -> None:
    db = _crashed_wal_db(tmp_path, checkpointed=checkpointed)
    before = _files(db)
    assert set(before) == {"argos.db", "argos.db-wal", "argos.db-shm"}

    config = Settings(_env_file=None, data_dir=db.parent, db_path=db)  # type: ignore[call-arg]
    with pytest.raises(LegacyDatabaseError, match="v0.3"), TestClient(create_app(config)):
        pass
    assert _files(db) == before

    with pytest.raises(LegacyDatabaseError, match="v0.3"):
        command.upgrade(_alembic(monkeypatch, db), "head")
    assert _files(db) == before  # main file, pending WAL frames and -shm, byte for byte


def test_a_crashed_ai_os_database_is_accepted_untouched(tmp_path: Path) -> None:
    db = _crashed_wal_db(tmp_path, checkpointed=False, table="space")
    before = _files(db)
    refuse_legacy_database(db)  # no error; the WAL was read from a copy
    assert _files(db) == before


@pytest.mark.parametrize("checkpointed", [True, False])
def test_a_symlinked_crashed_wal_v03_database_is_refused_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, checkpointed: bool
) -> None:
    db = _crashed_wal_db(tmp_path, checkpointed=checkpointed)
    links = tmp_path / "links"
    links.mkdir()
    link = links / "argos-os.db"
    link.symlink_to(db)
    before = _files(db)

    config = Settings(_env_file=None, data_dir=links, db_path=link)  # type: ignore[call-arg]
    with pytest.raises(LegacyDatabaseError, match="v0.3"), TestClient(create_app(config)):
        pass
    with pytest.raises(LegacyDatabaseError, match="v0.3"):
        command.upgrade(_alembic(monkeypatch, link), "head")

    assert _files(db) == before  # target's main file, -wal and -shm, byte for byte
    assert sorted(p.name for p in links.iterdir()) == ["argos-os.db"]  # no sidecars by the link


def test_agent_run_rebuild_keeps_rows_that_reference_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """8d1aca84cc9c rebuilds agent_run (SQLite batch mode); agent_run_step rows point at it
    and must survive both ways with foreign keys intact."""
    db = tmp_path / "argos-os.db"
    config = _alembic(monkeypatch, db)
    command.upgrade(config, "4813575aff00")
    now = "2026-12-06 00:00:00"
    with sqlite3.connect(db) as connection:
        connection.execute(
            "INSERT INTO space (id, name, slug, kind, position, created_at, updated_at) "
            "VALUES ('s1', 'work', 'work', 'project', 0, ?, ?)",
            (now, now),
        )
        connection.execute(
            "INSERT INTO agent_run (id, space_id, status, permission_mode, input_tokens, "
            "output_tokens, cost_usd, router_decision_json, created_at) "
            "VALUES ('r1', 's1', 'done', 'auto_edit', 30, 10, 0.5, ?, ?)",
            ('{"locality": "cloud"}', now),
        )
        connection.execute(
            "INSERT INTO agent_run_step (id, run_id, seq, kind, created_at) "
            "VALUES ('st1', 'r1', 1, 'tool_call', ?)",
            (now,),
        )

    def state() -> tuple[list[Any], list[Any], list[Any]]:
        with sqlite3.connect(db) as connection:
            connection.execute("PRAGMA foreign_keys=ON")
            runs = connection.execute("SELECT id, space_id FROM agent_run").fetchall()
            steps = connection.execute("SELECT id, run_id FROM agent_run_step").fetchall()
            broken = connection.execute("PRAGMA foreign_key_check").fetchall()
        return runs, steps, broken

    command.upgrade(config, "8d1aca84cc9c")
    assert state() == ([("r1", "s1")], [("st1", "r1")], [])
    with sqlite3.connect(db) as connection:
        metered = connection.execute("SELECT kind, cloud_tokens FROM agent_run").fetchall()
    assert metered == [("turn", 40)]  # earlier cloud usage carried over

    command.downgrade(config, "4813575aff00")
    assert state() == ([("r1", "s1")], [("st1", "r1")], [])


def test_a_migration_breaking_foreign_keys_is_rolled_back_whole(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = tmp_path / "argos-os.db"
    config = _alembic(monkeypatch, db)
    command.upgrade(config, "4813575aff00")
    with sqlite3.connect(db) as connection:  # a dangling row the final check will find
        connection.execute(
            "INSERT INTO agent_run_step (id, run_id, seq, kind, created_at) "
            "VALUES ('st1', 'missing', 1, 'tool_call', '2026-12-06')"
        )
    with pytest.raises(RuntimeError, match="foreign key check failed"):
        command.upgrade(config, "8d1aca84cc9c")
    with sqlite3.connect(db) as connection:
        version = connection.execute("SELECT version_num FROM alembic_version").fetchall()
        columns = {r[1] for r in connection.execute("PRAGMA table_info(agent_run)")}
    assert version == [("4813575aff00",)] and "kind" not in columns  # nothing applied


def test_bot_and_dream_migration_round_trips_a_populated_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """c454744e0702 rebuilds bot (batch add column) and adds dream_suggestion."""
    db = tmp_path / "argos-os.db"
    config = _alembic(monkeypatch, db)
    command.upgrade(config, "8d1aca84cc9c")
    now = "2026-12-06 00:00:00"
    with sqlite3.connect(db) as connection:
        connection.execute(
            "INSERT INTO bot (id, name, display_name, system_prompt, created_at, updated_at) "
            "VALUES ('b1', 'tutor', '튜터', 'be brief', ?, ?)",
            (now, now),
        )
    command.upgrade(config, "head")
    with sqlite3.connect(db) as connection:
        bots = connection.execute("SELECT id, name, permission_mode FROM bot").fetchall()
        connection.execute(
            "INSERT INTO dream_suggestion (id, fingerprint, title, body, prompt, status, "
            "expires_at, created_at, updated_at) VALUES ('d1', 'f', 't', '', 'p', 'pending', "
            "?, ?, ?)",
            (now, now, now),
        )
    assert bots == [("b1", "tutor", None)]
    command.downgrade(config, "8d1aca84cc9c")
    with sqlite3.connect(db) as connection:
        bots = connection.execute("SELECT id, name, system_prompt FROM bot").fetchall()
        tables = {r[0] for r in connection.execute("SELECT name FROM sqlite_master")}
    assert bots == [("b1", "tutor", "be brief")] and "dream_suggestion" not in tables


def test_knowledge_migration_round_trips_a_populated_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """2b1ca803da7e adds knowledge_source/doc/chunk and the FTS5 trigram table, and drops
    them again without touching the rest."""
    db = tmp_path / "argos-os.db"
    config = _alembic(monkeypatch, db)
    command.upgrade(config, "c454744e0702")
    now = "2026-12-06 00:00:00"
    with sqlite3.connect(db) as connection:
        connection.execute(
            "INSERT INTO space (id, name, slug, kind, position, private, created_at, "
            "updated_at) VALUES ('s1', '강의', 'class', 'workspace', 0, 0, ?, ?)",
            (now, now),
        )
    command.upgrade(config, "head")
    with sqlite3.connect(db) as connection:
        connection.execute(
            "INSERT INTO knowledge_doc (id, space_id, source_type, path, rel_path, title, "
            "size, mtime, status, chunk_count, created_at, updated_at) VALUES ('d1', 's1', "
            "'upload', '/x/notes.md', 'notes.md', 'notes.md', 10, 0, 'ready', 1, ?, ?)",
            (now, now),
        )
        connection.execute(
            "INSERT INTO knowledge_chunk (id, doc_id, chunk_index, content, token_count) "
            "VALUES ('c1', 'd1', 0, '운영체제 스케줄링', 2)"
        )
        connection.execute(
            "INSERT INTO knowledge_fts (content, chunk_id) VALUES ('운영체제 스케줄링', 'c1')"
        )
        hits = connection.execute(
            "SELECT chunk_id FROM knowledge_fts WHERE knowledge_fts MATCH '\"스케줄\"'"
        ).fetchall()
    assert hits == [("c1",)]
    command.downgrade(config, "c454744e0702")
    with sqlite3.connect(db) as connection:
        tables = {r[0] for r in connection.execute("SELECT name FROM sqlite_master")}
        spaces = connection.execute("SELECT id, name FROM space").fetchall()
    assert spaces == [("s1", "강의")]
    assert not {t for t in tables if t.startswith("knowledge")}


def test_connectors_migration_round_trips_a_populated_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """02515f58539a adds source_link, automation_rule/run, push_subscription and
    runtime_state, and drops them again without touching the rest."""
    db = tmp_path / "argos-os.db"
    config = _alembic(monkeypatch, db)
    command.upgrade(config, "2b1ca803da7e")
    now = "2026-12-06 00:00:00"
    with sqlite3.connect(db) as connection:
        connection.execute(
            "INSERT INTO space (id, name, slug, kind, position, private, created_at, "
            "updated_at) VALUES ('s1', '강의', 'class', 'workspace', 0, 0, ?, ?)",
            (now, now),
        )
        connection.execute(
            "INSERT INTO event (id, space_id, title, start_date, end_date, created_at, "
            "updated_at) VALUES ('e1', 's1', '시험', '2026-12-10', '2026-12-11', ?, ?)",
            (now, now),
        )
    command.upgrade(config, "head")
    with sqlite3.connect(db) as connection:
        connection.execute(
            "INSERT INTO source_link (id, object_type, object_id, source, external_id, "
            "container, container_name, uid, read_only, created_at, updated_at) VALUES "
            "('l1', 'event', 'e1', 'icloud', 'https://x/a.ics', 'https://x/', 'Argos', "
            "'event-e1@argos', 0, ?, ?)",
            (now, now),
        )
        connection.execute(
            "INSERT INTO automation_rule (id, name, enabled, trigger_kind, cron_expr, "
            "space_id, prompt_template, require_approval, created_at, updated_at) VALUES "
            "('r1', '아침', 1, 'cron', '0 8 * * *', 's1', '정리해 줘', 1, ?, ?)",
            (now, now),
        )
        connection.execute(
            "INSERT INTO automation_run (id, rule_id, trigger, status, created_at) "
            "VALUES ('u1', 'r1', 'cron', 'started', ?)",
            (now,),
        )
        connection.execute(
            "INSERT INTO push_subscription (id, endpoint, p256dh, auth, label, created_at) "
            "VALUES ('p1', 'https://fcm.googleapis.com/x', 'k', 'a', '', ?)",
            (now,),
        )
        connection.execute(
            "INSERT INTO runtime_state (key, value_json, updated_at) VALUES ('c', '1', ?)",
            (now,),
        )
        with pytest.raises(sqlite3.IntegrityError):  # one link per outside item
            connection.execute(
                "INSERT INTO source_link (id, object_type, object_id, source, external_id, "
                "container, container_name, uid, read_only, created_at, updated_at) VALUES "
                "('l2', 'event', 'e1', 'icloud', 'https://x/a.ics', '', '', '', 1, ?, ?)",
                (now, now),
            )
    command.downgrade(config, "2b1ca803da7e")
    with sqlite3.connect(db) as connection:
        events = connection.execute("SELECT id, title FROM event").fetchall()
    assert events == [("e1", "시험")]
    gone = {"source_link", "automation_rule", "automation_run", "push_subscription"}
    assert not gone & _tables(db) and "runtime_state" not in _tables(db)


def test_artifact_state_migration_round_trips_a_populated_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """05bb76168462 adds artifact_state (cascading with its space) and drops it again
    without touching the rest."""
    db = tmp_path / "argos-os.db"
    config = _alembic(monkeypatch, db)
    command.upgrade(config, "02515f58539a")
    now = "2026-12-07 00:00:00"
    with sqlite3.connect(db) as connection:
        connection.execute(
            "INSERT INTO space (id, name, slug, kind, position, private, created_at, "
            "updated_at) VALUES ('s1', '강의', 'class', 'workspace', 0, 0, ?, ?)",
            (now, now),
        )
        connection.execute(
            "INSERT INTO runtime_state (key, value_json, updated_at) VALUES ('c', '1', ?)",
            (now,),
        )
    command.upgrade(config, "head")
    with sqlite3.connect(db) as connection:
        connection.execute("PRAGMA foreign_keys = ON")  # a no-op inside a transaction
        connection.execute(
            "INSERT INTO artifact_state (id, space_id, state_json, created_at, updated_at) "
            "VALUES ('a1', 's1', '{\"n\": 3}', ?, ?)",
            (now, now),
        )
        assert connection.execute("SELECT state_json FROM artifact_state").fetchall() == [
            ('{"n": 3}',)
        ]
        with pytest.raises(sqlite3.IntegrityError):  # a state belongs to an existing space
            connection.execute(
                "INSERT INTO artifact_state (id, space_id, created_at, updated_at) "
                "VALUES ('a2', 'gone', ?, ?)",
                (now, now),
            )
    command.downgrade(config, "02515f58539a")
    with sqlite3.connect(db) as connection:
        spaces = connection.execute("SELECT id, name FROM space").fetchall()
        state = connection.execute("SELECT key FROM runtime_state").fetchall()
    assert spaces == [("s1", "강의")] and state == [("c",)]
    assert "artifact_state" not in _tables(db)


def test_memory_provenance_migration_keeps_existing_memories_both_ways(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """02aaa488e5a3 adds provenance and lifecycle columns: memories saved before it become
    active explicit ones with no source (출처 미지정), and come back unchanged on downgrade."""
    db = tmp_path / "argos-os.db"
    config = _alembic(monkeypatch, db)
    command.upgrade(config, "05bb76168462")
    now = "2026-12-06 00:00:00"
    with sqlite3.connect(db) as connection:
        connection.execute(
            "INSERT INTO memory (id, scope, content, created_at, updated_at) "
            "VALUES ('m1', 'main', '커피는 디카페인', ?, ?)",
            (now, now),
        )

    command.upgrade(config, "02aaa488e5a3")
    with sqlite3.connect(db) as connection:
        row = connection.execute(
            "SELECT id, content, origin, status, source_message_id, source_space_id, "
            "expires_at, superseded_by_id FROM memory"
        ).fetchall()
    assert row == [("m1", "커피는 디카페인", "explicit", "active", None, None, None, None)]

    command.downgrade(config, "05bb76168462")
    with sqlite3.connect(db) as connection:
        assert connection.execute("SELECT id, scope, content FROM memory").fetchall() == [
            ("m1", "main", "커피는 디카페인")
        ]
        columns = {r[1] for r in connection.execute("PRAGMA table_info(memory)")}
    assert "origin" not in columns and "status" not in columns


def test_task_delegation_migration_keeps_tasks_and_their_references(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """5c52f47ade8a rebuilds task (SQLite batch mode) with delegation columns: existing
    tasks wait on no one and have no source, and survive the way back with foreign keys
    intact."""
    db = tmp_path / "argos-os.db"
    config = _alembic(monkeypatch, db)
    command.upgrade(config, "02aaa488e5a3")
    now = "2026-12-06 00:00:00"
    with sqlite3.connect(db) as connection:
        connection.execute(
            "INSERT INTO space (id, name, slug, kind, position, created_at, updated_at) "
            "VALUES ('s1', 'work', 'work', 'workspace', 0, ?, ?)",
            (now, now),
        )
        connection.execute(
            "INSERT INTO task (id, space_id, title, status, position, created_at, updated_at) "
            "VALUES ('t1', 's1', '보고서', 'review', 0, ?, ?)",
            (now, now),
        )

    def broken() -> list[Any]:
        with sqlite3.connect(db) as connection:
            connection.execute("PRAGMA foreign_keys=ON")
            return connection.execute("PRAGMA foreign_key_check").fetchall()

    command.upgrade(config, "5c52f47ade8a")
    with sqlite3.connect(db) as connection:
        rows = connection.execute(
            "SELECT id, space_id, title, status, waiting_on, source_message_id, run_id, "
            "bot_id, artifact_step_id FROM task"
        ).fetchall()
    assert rows == [("t1", "s1", "보고서", "review", "none", None, None, None, None)]
    assert broken() == []

    command.downgrade(config, "02aaa488e5a3")
    with sqlite3.connect(db) as connection:
        assert connection.execute("SELECT id, space_id, title, status FROM task").fetchall() == [
            ("t1", "s1", "보고서", "review")
        ]
        columns = {r[1] for r in connection.execute("PRAGMA table_info(task)")}
    assert "waiting_on" not in columns and broken() == []


def test_follow_up_migration_round_trips_with_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """f952ebb03ff0 adds the follow_up table: existing rows are untouched both ways, and
    a follow-up saved in it reads back as written."""
    db = tmp_path / "argos-os.db"
    config = _alembic(monkeypatch, db)
    command.upgrade(config, "5c52f47ade8a")
    now = "2026-12-06 00:00:00"
    with sqlite3.connect(db) as connection:
        connection.execute(
            "INSERT INTO space (id, name, slug, kind, position, created_at, updated_at) "
            "VALUES ('s1', 'work', 'work', 'workspace', 0, ?, ?)",
            (now, now),
        )

    command.upgrade(config, "f952ebb03ff0")
    with sqlite3.connect(db) as connection:
        connection.execute(
            "INSERT INTO follow_up (id, space_id, prompt, due_at, status, created_at, "
            "updated_at) VALUES ('f1', 's1', '발표는 어땠어?', ?, 'scheduled', ?, ?)",
            ("2026-12-08 09:00:00", now, now),
        )
        rows = connection.execute(
            "SELECT id, space_id, prompt, status, target_ref, asked_message_id FROM follow_up"
        ).fetchall()
    assert rows == [("f1", "s1", "발표는 어땠어?", "scheduled", None, None)]

    command.downgrade(config, "5c52f47ade8a")
    assert "follow_up" not in _tables(db)
    with sqlite3.connect(db) as connection:
        assert connection.execute("SELECT id FROM space").fetchall() == [("s1",)]
    command.upgrade(config, "head")
    assert "follow_up" in _tables(db)


def test_drafts_migration_round_trips_with_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """aa0df3321f62 adds draft and draft_comment: existing rows survive both ways, and a
    draft with a comment reads back as written."""
    db = tmp_path / "argos-os.db"
    config = _alembic(monkeypatch, db)
    command.upgrade(config, "f952ebb03ff0")
    now = "2026-12-12 00:00:00"
    with sqlite3.connect(db) as connection:
        connection.execute(
            "INSERT INTO space (id, name, slug, kind, position, created_at, updated_at) "
            "VALUES ('s1', 'work', 'work', 'workspace', 0, ?, ?)",
            (now, now),
        )

    command.upgrade(config, "aa0df3321f62")
    with sqlite3.connect(db) as connection:
        connection.execute(
            "INSERT INTO draft (id, space_id, title, content, revision, created_at, "
            "updated_at) VALUES ('d1', 's1', '보고서', '첫 문단\n\n둘째 문단', 2, ?, ?)",
            (now, now),
        )
        connection.execute(
            "INSERT INTO draft_comment (id, draft_id, revision, paragraph_index, quote, body, "
            "status, created_at, updated_at) "
            "VALUES ('c1', 'd1', 2, 1, '둘째 문단', '더 짧게', 'open', ?, ?)",
            (now, now),
        )
        drafts = connection.execute(
            "SELECT id, title, revision, source_step_id, task_id FROM draft"
        ).fetchall()
        comments = connection.execute(
            "SELECT id, paragraph_index, status, proposed_text FROM draft_comment"
        ).fetchall()
    assert drafts == [("d1", "보고서", 2, None, None)]
    assert comments == [("c1", 1, "open", None)]

    command.downgrade(config, "f952ebb03ff0")
    assert not {"draft", "draft_comment"} & _tables(db)
    with sqlite3.connect(db) as connection:
        assert connection.execute("SELECT id FROM space").fetchall() == [("s1",)]
    command.upgrade(config, "head")
    assert {"draft", "draft_comment"} <= _tables(db)
