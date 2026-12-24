"""`fx.instrument_spread_history` against a real PostgreSQL (migration 20261007_0011 and the
sampled append in `record_spread_observation`). Opt-in like the other postgres tests: needs
an EMPTY dedicated worker_test_* database, and leaves it empty."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from app.market_data.application.spread_tracking import record_spread_observation
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

import postgres_support
from postgres_support import migrate

pytestmark = postgres_support.marks
START = datetime(2026, 10, 1, 0, 0, 0, tzinfo=UTC)


@pytest.fixture(scope="module")
def engine():
    yield from postgres_support.scratch_engine()


@pytest.fixture
def instrument_id(engine):
    instrument = uuid4()
    with engine.begin() as connection:
        connection.execute(
            text("""
            INSERT INTO fx.instrument(id,exchange_id,market_id,symbol,base_asset,quote_asset,
              price_scale,quantity_scale,tick_size,step_size)
            SELECT :id,e.id,m.id,CAST(:id AS text),'BTC','USDT',2,4,0.01,0.0001
            FROM fx.exchange e CROSS JOIN fx.market m
            WHERE e.code='binance_public' AND m.code='crypto_spot'
            """),
            {"id": instrument},
        )
    return instrument


def _record(engine, instrument_id, at, bid="100", ask="101"):
    with sessionmaker(engine)() as db:
        record_spread_observation(
            db, instrument_id, bid=Decimal(bid), ask=Decimal(ask), observed_at=at, source="test"
        )


def _history(engine, instrument_id):
    with engine.connect() as connection:
        return connection.execute(
            text(
                "SELECT observed_at, bid, ask FROM fx.instrument_spread_history "
                "WHERE instrument_id = :id ORDER BY observed_at"
            ),
            {"id": instrument_id},
        ).all()


def test_observations_inside_the_window_are_not_stored_again(engine, instrument_id):
    _record(engine, instrument_id, START)
    _record(engine, instrument_id, START + timedelta(seconds=30), ask="102")
    _record(engine, instrument_id, START + timedelta(seconds=299), ask="103")
    _record(engine, instrument_id, START + timedelta(seconds=300), ask="104")
    _record(engine, instrument_id, START + timedelta(seconds=330), ask="106")
    _record(engine, instrument_id, START + timedelta(seconds=700), ask="105")

    rows = _history(engine, instrument_id)

    assert [r.observed_at for r in rows] == [
        START,
        START + timedelta(seconds=300),
        START + timedelta(seconds=700),
    ]
    assert [r.ask for r in rows] == [Decimal(101), Decimal(104), Decimal(105)]


def test_the_latest_value_still_follows_every_observation(engine, instrument_id):
    _record(engine, instrument_id, START)
    _record(engine, instrument_id, START + timedelta(seconds=5), bid="100.5", ask="101.5")

    with engine.connect() as connection:
        latest = connection.execute(
            text("SELECT bid, ask FROM fx.instrument_spread WHERE instrument_id = :id"),
            {"id": instrument_id},
        ).one()

    assert (latest.bid, latest.ask) == (Decimal("100.5"), Decimal("101.5"))
    assert len(_history(engine, instrument_id)) == 1


def test_a_replayed_observation_is_not_an_error(engine, instrument_id):
    _record(engine, instrument_id, START)
    _record(engine, instrument_id, START)

    assert len(_history(engine, instrument_id)) == 1


def test_a_missing_history_table_does_not_break_the_latest_value(engine, instrument_id):
    migrate(engine, "20261002_0010", downgrade=True)
    try:
        _record(engine, instrument_id, START)
        with engine.connect() as connection:
            stored = connection.scalar(
                text("SELECT count(*) FROM fx.instrument_spread WHERE instrument_id = :id"),
                {"id": instrument_id},
            )
        assert stored == 1
    finally:
        migrate(engine, "head")
