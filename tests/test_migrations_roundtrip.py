"""Opt-in integration test; requires an EMPTY dedicated worker_test_* database.

Verifies that the full Alembic migration chain (base -> head -> base -> head -> base)
runs cleanly against a real PostgreSQL database. This does not check per-migration data
preservation (see test_worker_leases_postgres.py for the 0004<->0005 data round-trip);
it only checks that every upgrade/downgrade step in the chain executes without error and
that "downgrade to base" actually leaves the database empty (no leftover objects).

Like the other worker_test_* files, it needs an empty database and leaves it empty, so they
can all run in one session.
"""

import pytest
from sqlalchemy import text

import postgres_support
from postgres_support import migrate

pytestmark = postgres_support.marks


def non_system_table_count(connection) -> int:
    # Excludes alembic_version: Alembic creates this bookkeeping table itself
    # (outside any of our own migrations) to track the current revision, and
    # does not drop it on a downgrade to base -- that is expected Alembic
    # behavior, not a leftover object from one of *our* migrations.
    return connection.scalar(
        text(
            "SELECT count(*) FROM information_schema.tables "
            "WHERE table_schema NOT IN ('pg_catalog','information_schema') "
            "AND table_name != 'alembic_version'"
        )
    )


@pytest.fixture(scope="module")
def engine():
    """Empty and not migrated: the test below runs the migrations itself."""
    engine = postgres_support.empty_test_engine()
    try:
        yield engine
    finally:
        engine.dispose()


def test_full_chain_upgrade_downgrade_roundtrip(engine):
    # base -> head: every migration's upgrade() must apply cleanly to an empty database.
    migrate(engine, "head")
    with engine.connect() as connection:
        assert (
            connection.scalar(
                text("SELECT count(*) FROM information_schema.schemata WHERE schema_name = 'fx'")
            )
            == 1
        )
        assert non_system_table_count(connection) > 0

    # head -> base: every migration's downgrade() must apply cleanly, ending fully empty.
    migrate(engine, "base", downgrade=True)
    with engine.connect() as connection:
        assert (
            connection.scalar(
                text("SELECT count(*) FROM information_schema.schemata WHERE schema_name = 'fx'")
            )
            == 0
        )
        assert non_system_table_count(connection) == 0

    # Re-running upgrade after a full downgrade must also work (not just the first time).
    migrate(engine, "head")
    with engine.connect() as connection:
        assert non_system_table_count(connection) > 0

    # Leave the database empty for the next test file in this CI job. This
    # drops alembic_version too (see non_system_table_count above): the other
    # files in this CI job check emptiness with their own literal query, not
    # this helper, so the table must actually be gone, not just excluded here.
    migrate(engine, "base", downgrade=True)
    with engine.connect() as connection:
        connection.execute(text("DROP TABLE IF EXISTS alembic_version"))
        connection.commit()
        assert non_system_table_count(connection) == 0
        assert (
            connection.scalar(
                text(
                    "SELECT count(*) FROM information_schema.tables "
                    "WHERE table_schema NOT IN ('pg_catalog','information_schema')"
                )
            )
            == 0
        )
