import logging
import shutil
import sqlite3
import tempfile
from pathlib import Path
from typing import Any

from sqlalchemy import event, make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

log = logging.getLogger(__name__)


class Base(DeclarativeBase):
    pass


class LegacyDatabaseError(RuntimeError):
    """The file is a v0.3 Argos database (channels, not spaces)."""


def _tables(path: Path, *, immutable: bool) -> set[str]:
    # immutable=1: no locks, no -shm, no recovery, no checkpoint; reads the main file only.
    uri = f"{path.resolve().as_uri()}?mode=ro" + ("&immutable=1" if immutable else "")
    connection = sqlite3.connect(uri, uri=True)
    try:
        rows = connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        return {r[0] for r in rows}
    finally:
        connection.close()


def refuse_legacy_database(path: Path) -> None:
    """Raises LegacyDatabaseError for a v0.3 database without changing a byte of it or of
    its -wal/-shm files (a read-write connection would checkpoint them on close). Runs
    before any engine opens the file."""
    # SQLite follows a symlink and keeps -wal/-shm next to the target, not the alias.
    path = path.resolve()
    if not path.is_file() or path.stat().st_size == 0:
        return
    tables = _tables(path, immutable=True)
    wal = path.with_name(path.name + "-wal")
    if "channel" not in tables and not tables & {"space", "event_log"} and wal.is_file():
        # Not decided by the main file alone (e.g. tables still only in the WAL): look at
        # a copy, so recovery and checkpointing happen to the copy.
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / "db"
            shutil.copyfile(path, copy)
            shutil.copyfile(wal, copy.with_name("db-wal"))
            tables = _tables(copy, immutable=False)
    if "channel" in tables:
        raise LegacyDatabaseError(
            f"{path} is a v0.3 Argos database; point ARGOS_DB_PATH at a new file"
        )


def _set_sqlite_pragmas(dbapi_conn: Any, _record: Any) -> None:
    cursor = dbapi_conn.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA busy_timeout=5000")
    cursor.close()
    _load_sqlite_vec(dbapi_conn)


def _load_sqlite_vec(dbapi_conn: Any) -> None:
    """sqlite-vec's vector functions (vec_distance_cosine) for knowledge search. Optional:
    without it (no wheel, a Python built without extension loading) search computes the
    distances in Python instead (knowledge.vector_backend)."""
    try:
        import sqlite_vec  # pyright: ignore[reportMissingTypeStubs]

        path: str = sqlite_vec.loadable_path()

        async def load(conn: Any) -> None:
            await conn.enable_load_extension(True)
            try:
                await conn.load_extension(path)
            finally:
                await conn.enable_load_extension(False)

        dbapi_conn.run_async(load)
    except Exception as exc:
        log.info("sqlite-vec not loaded (%s); vector search runs in Python", exc)


def make_engine(url: str) -> AsyncEngine:
    """Refuses a v0.3 database first (read-only), so app start and Alembic never open it."""
    database = make_url(url).database
    if database and database != ":memory:":
        refuse_legacy_database(Path(database))
    engine = create_async_engine(url)
    event.listen(engine.sync_engine, "connect", _set_sqlite_pragmas)
    return engine


def make_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)
