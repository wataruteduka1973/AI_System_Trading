"""The two monthly checks on the paper bots, against a real PostgreSQL:
`scripts/check_paper_parity.py` (does the bot decide what the backtest would?) and
`scripts/report_paper_performance.py` (what did it make?). Both only read."""

import importlib.util
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from app.market_data.application.public_research import RESEARCH_EXCHANGE_CODE
from app.models.connections import Exchange
from app.models.strategy import Signal
from app.models.trading import LedgerEntry, TradeOrder
from sqlalchemy import func, select, text, update

import postgres_support
from trading_world import BAR, World

pytestmark = postgres_support.marks

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


parity = _load("check_paper_parity")
report = _load("report_paper_performance")


@pytest.fixture(scope="module")
def sessions():
    yield from postgres_support.scratch_sessions()


@pytest.fixture(autouse=True)
def no_other_bots(sessions) -> None:
    """Both scripts read every bot in the database, so each test starts with none."""
    with sessions() as db:
        db.execute(
            text("TRUNCATE fx.workspace, fx.instrument, fx.outbox_event, fx.system_event CASCADE")
        )
        db.commit()


@pytest.fixture
def world(sessions):
    """A bot on public production prices, as the paper bots are, not yet started."""
    with sessions() as db:
        made = World(db, bot_name=f"paper-{uuid4().hex[:6]}")
        made.instrument.exchange_id = db.scalar(
            select(Exchange.id).where(Exchange.code == RESEARCH_EXCHANGE_CODE)
        )
        db.commit()
        yield made


@pytest.fixture
def run(sessions, monkeypatch, capsys):
    """Runs one of the scripts against the test database."""

    def run_script(script, *args: str) -> tuple[int, str]:
        monkeypatch.setattr(script, "SessionLocal", sessions)
        monkeypatch.setattr(sys, "argv", [script.__name__, *args])
        code = script.main()
        return code, capsys.readouterr().out

    return run_script


def bought_on(world: World, *, breakout_closed: datetime) -> None:
    """The bot bought the breakout bar and counts as running since just before it closed."""
    world.breakout(ended=breakout_closed)
    world.start()
    assert world.evaluate()["action"] == "opened"
    world.run.started_at = breakout_closed - timedelta(minutes=1)
    world.db.commit()


def recorded(world: World) -> tuple[int, int, int]:
    """How many rows the scripts could have added to."""
    world.db.expire_all()
    counts = tuple(
        world.db.scalar(select(func.count()).select_from(model))
        for model in (Signal, TradeOrder, LedgerEntry)
    )
    world.db.commit()
    return counts


# ---- check_paper_parity ----


def test_parity_agrees_when_the_bot_did_what_the_backtest_would(world, run) -> None:
    bought_on(world, breakout_closed=datetime.now(UTC) - timedelta(minutes=1))
    before = recorded(world)

    code, out = run(parity, "--bot", world.bot.name)

    assert code == 0, out
    assert "1. signals: 1 match, 0 mismatch" in out
    assert "never evaluated: 0" in out
    assert "3. live fills: 1" in out
    assert "=> 1/1 bot(s) consistent with the backtest" in out
    # --all finds the same bot through its public-price instrument.
    assert run(parity, "--all")[0] == 0
    assert recorded(world) == before


def test_parity_fails_when_a_recorded_signal_is_not_what_the_strategy_says(world, run) -> None:
    bought_on(world, breakout_closed=datetime.now(UTC) - timedelta(minutes=1))
    world.db.execute(update(Signal).values(action="sell"))
    world.db.commit()

    code, out = run(parity, "--bot", world.bot.name)

    assert code == 1
    assert "1. signals: 0 match, 1 mismatch" in out
    assert "recorded=sell recomputed=buy" in out
    assert "=> 0/1 bot(s) consistent with the backtest" in out


def test_parity_names_a_missed_exit(world, run) -> None:
    bought_on(world, breakout_closed=datetime.now(UTC) - BAR - timedelta(minutes=1))
    # The worker was down when the price fell below the exit channel, after the buy.
    world.bar(99, 99, 90, 95, close_time=datetime.now(UTC))

    code, out = run(parity, "--bot", world.bot.name)

    assert "never evaluated: 1" in out
    assert "would have been sell  <- a missed exit" in out
    assert code == 0  # reported, not a failure: the recorded signals still agree


@pytest.mark.parametrize("args", [["--bot", "no-such-bot"], ["--all"]])
def test_parity_fails_when_there_is_no_bot_to_check(run, args) -> None:
    code, out = run(parity, *args)

    assert code == 1
    assert "[NG] no matching bot" in out


def test_parity_fails_for_a_bot_that_never_started(world, run) -> None:
    code, out = run(parity, "--bot", world.bot.name)

    assert code == 1
    assert "has never been started" in out


# ---- report_paper_performance ----


def test_the_report_says_so_when_no_bot_has_run(run) -> None:
    assert run(report) == (0, "No paper bot has run a resolvable strategy yet.\n")


def test_the_report_values_the_open_position_and_names_the_bar_it_missed(world, run) -> None:
    closed = datetime.now(UTC) - BAR - timedelta(minutes=1)
    # Enough older bars to warm up the strategy and to have past windows to compare with.
    for index in range(280):
        world.bar(100, 101, 99, 100, close_time=closed - BAR * (340 - index))
    bought_on(world, breakout_closed=closed)
    # The money was there before the first bar, as with a bot that has been running.
    world.db.execute(
        update(LedgerEntry)
        .where(LedgerEntry.entry_type == "deposit")
        .values(occurred_at=closed - BAR * 400)
    )
    world.db.commit()
    world.bar(110, 121, 110, 120, close_time=datetime.now(UTC))  # closed after the buy
    before = recorded(world)

    code, out = run(report)

    assert code == 0, out
    assert "=== donchian-55-20-stop-loss v1: 1 bot(s), 4h" in out
    # 9.0909 bought at 110, marked at 120, less the 0.1% fee: +89.9 on 10,000.
    live = next(line for line in out.splitlines() if line.strip().startswith("live "))
    assert "+0.90%" in live
    assert "same-period backtest" in out
    assert "expected range over" in out and "historical windows" in out
    assert f"open now: live {world.instrument.symbol} 9.0909 @ 110\n" in out
    assert "unevaluated bars 1" in out
    assert recorded(world) == before
    assert world.position().quantity == Decimal("9.0909")


def test_round_prices_and_quantities_are_printed_as_plain_numbers() -> None:
    """The database returns 18 decimal places; stripping them must not leave "6E+4"."""
    shown = report._position(
        "BTCUSDT", Decimal("100.000000000000000000"), Decimal("60000.000000000000000000")
    )

    assert shown == "BTCUSDT 100 @ 60000"


def test_the_report_counts_why_orders_were_refused_at_the_normal_limit(world, run) -> None:
    world.breakout(ended=datetime.now(UTC) - BAR * 3)  # three bars late: the limit is two
    world.start()
    world.run.started_at = world.last_close - timedelta(minutes=1)
    world.db.commit()
    assert world.evaluate()["action"] == "denied"

    code, out = run(report)

    assert code == 0, out
    assert "refused by the Risk Gate: data_delay 1" in out
