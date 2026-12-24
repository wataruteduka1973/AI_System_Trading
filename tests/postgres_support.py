"""Shared setup for the tests that need a real PostgreSQL (`WORKER_TEST_DATABASE_URL`).

A module makes its own `sessions` fixture from `scratch_sessions`::

    @pytest.fixture(scope="module")
    def sessions():
        yield from postgres_support.scratch_sessions()

Every module gets an empty database and leaves it empty, so they can run in one session.
"""

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

TEST_URL = os.environ.get("WORKER_TEST_DATABASE_URL")
ROOT = Path(__file__).resolve().parents[1]

marks = [
    pytest.mark.postgres,
    pytest.mark.skipif(not TEST_URL, reason="Requires dedicated WORKER_TEST_DATABASE_URL"),
]


def migrate(engine: Engine, revision: str = "head", *, downgrade: bool = False) -> None:
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "alembic"))
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        (command.downgrade if downgrade else command.upgrade)(config, revision)


def empty_test_engine() -> Engine:
    """An engine on the test database. Refuses one that is not a dedicated `worker_test_*`
    database, or that already holds tables."""
    assert TEST_URL is not None
    url = make_url(TEST_URL)
    if not (url.database or "").startswith("worker_test_"):
        pytest.fail("Refusing non-test database; name must start with worker_test_")
    engine = create_engine(url, connect_args={"connect_timeout": 5})
    with engine.connect() as connection:
        if connection.scalar(
            text(
                "SELECT count(*) FROM information_schema.tables "
                "WHERE table_schema NOT IN ('pg_catalog','information_schema')"
            )
        ):
            pytest.fail("Refusing a non-empty test database; use a fresh worker_test_* database")
    return engine


def drop_schema(engine: Engine) -> None:
    """Leaves the database empty whatever rows the tests left. A downgrade would refuse a table
    holding paper orders; the downgrades themselves are checked in test_migrations_roundtrip.py."""
    with engine.begin() as connection:
        connection.execute(text("DROP SCHEMA IF EXISTS fx CASCADE"))
        connection.execute(text("DROP TABLE IF EXISTS alembic_version"))


def scratch_engine() -> Iterator[Engine]:
    """An engine on the migrated test database, emptied afterwards."""
    engine = empty_test_engine()
    try:
        migrate(engine)
        yield engine
    finally:
        drop_schema(engine)
        engine.dispose()


def scratch_sessions() -> Iterator[sessionmaker[Session]]:
    """`scratch_engine` as a session factory."""
    for engine in scratch_engine():
        yield sessionmaker(engine, autoflush=False, expire_on_commit=False)
