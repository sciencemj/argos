import asyncio
from logging.config import fileConfig
from typing import Any, Literal

from sqlalchemy import event
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncEngine

from alembic import context
from argos import models  # registers tables on Base.metadata
from argos.config import settings
from argos.db import Base, make_engine  # make_engine refuses a v0.3 database

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def render_item(type_: str, obj: Any, autogen_context: Any) -> str | Literal[False]:
    # Migrations must not import app code; UTCDateTime is a plain DATETIME column.
    if type_ == "type" and isinstance(obj, models.UTCDateTime):
        return "sa.DateTime()"
    return False


def include_object(
    obj: Any, name: str | None, type_: str, reflected: bool, compare_to: Any
) -> bool:
    # FTS5 virtual tables and their shadow tables are made by hand (models.KNOWLEDGE_FTS).
    return not (type_ == "table" and (name or "").startswith("knowledge_fts"))


def run_migrations_offline() -> None:
    context.configure(
        url=settings.db_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=True,
        render_item=render_item,
        include_object=include_object,
    )
    with context.begin_transaction():
        context.run_migrations()


class ForeignKeyCheckError(RuntimeError):
    """A migration left rows pointing at rows that do not exist."""


def do_run_migrations(connection: Connection) -> None:
    sqlite = connection.dialect.name == "sqlite"
    # SQLite cannot ALTER most columns in place; batch mode recreates the table.
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        render_as_batch=True,
        render_item=render_item,
        include_object=include_object,
        transactional_ddl=True,  # with the BEGIN below, a failed run leaves no trace
    )
    with context.begin_transaction():
        context.run_migrations()
        if sqlite:
            broken = connection.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
            if broken:  # rolls the whole run back
                raise ForeignKeyCheckError(f"foreign key check failed: {broken[:5]}")


def _sqlite_for_migrations(engine: AsyncEngine) -> None:
    """Batch mode rebuilds a table (copy, DROP TABLE, rename); with foreign keys on,
    dropping a table other rows reference fails, so they are off for migrations and
    checked as a whole before commit (PRAGMA foreign_keys only works outside a
    transaction: set per connection). The driver commits DDL on its own; SQLAlchemy's
    SQLite recipe (no driver transactions, an explicit BEGIN) makes it transactional."""

    @event.listens_for(engine.sync_engine, "connect")
    def connect(dbapi_connection: Any, _record: Any) -> None:
        dbapi_connection.isolation_level = None
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=OFF")
        cursor.close()

    @event.listens_for(engine.sync_engine, "begin")
    def begin(connection: Connection) -> None:
        connection.exec_driver_sql("BEGIN")


async def run_async_migrations() -> None:
    settings.db_file.parent.mkdir(parents=True, exist_ok=True)
    engine = make_engine(settings.db_url)
    if engine.dialect.name == "sqlite":
        _sqlite_for_migrations(engine)
    async with engine.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_async_migrations())
