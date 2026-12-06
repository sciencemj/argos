import asyncio
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from argos.config import Settings
from argos.db import Base, make_engine
from argos.main import create_app


async def _create_schema(url: str) -> None:
    engine = make_engine(url)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    await engine.dispose()


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    # _env_file=None: a developer's backend/.env never leaks into tests.
    config = Settings(_env_file=None, data_dir=tmp_path, db_path=tmp_path / "test.db")  # type: ignore[call-arg]
    asyncio.run(_create_schema(config.db_url))
    return config


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as test_client:
        yield test_client
