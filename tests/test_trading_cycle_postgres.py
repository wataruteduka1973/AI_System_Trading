"""The paper bot's evaluation cycle against a real PostgreSQL: the approved strategy, the Risk
Gate, the order flow and ledger, stop-loss, halts and the emergency stop, none of them stubbed.
This is the path that decides what a bot buys and sells.

Bars are 4h. The market is flat at 100 (high 101, low 99) until a bar closes at 110, which is a
55-bar breakout. Bars added after an entry close in the future, because a stop is only checked on
bars that closed after the position was opened."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from app.models.audit import SystemEvent
from app.models.strategy import RiskDecision, Signal, TradingBot
from app.models.trading import TradeOrder
from app.monitoring import system_status
from app.trading.application import (
    bot_evaluation,
    bot_execution_loop,
    bot_lifecycle,
    decision_history,
    emergency_stop,
    stop_monitoring,
    trading_halt,
    worker_watchdog,
)
from app.trading.application.paper_provisioning import create_approved_bot
from sqlalchemy import func, select

import postgres_support
from trading_world import BAR, World

pytestmark = postgres_support.marks


@pytest.fixture(scope="module")
def sessions():
    yield from postgres_support.scratch_sessions()


@pytest.fixture
def world(sessions):
    with sessions() as db:
        yield World(db)


@pytest.fixture
def bought(world):
    """A running bot that has just bought the breakout."""
    world.breakout()
    world.start()
    assert world.evaluate()["action"] == "opened"
    return world


def test_a_breakout_is_bought_sized_and_given_a_stop_and_only_once(bought) -> None:
    position = bought.position()
    decision = bought.db.scalar(
        select(RiskDecision).join(Signal).where(Signal.workspace_id == bought.workspace_id)
    )
    stop_distance = Decimal(decision.rule_results["quantity_calculation"]["stop_distance"])

    # 10% of the 10,000 cash at 110, rounded down to the step: the tightest limit here.
    assert decision.outcome == "allow_with_adjustment"
    assert (position.status, position.side, position.quantity) == (
        "open",
        "long",
        Decimal("9.0909"),
    )
    assert bought.orders() == [("buy", "dummy", Decimal(110))]
    # ATR(14) of thirteen 2-wide bars and one 11-wide bar is 37/14; the stop is twice that away.
    assert position.stop_price == pytest.approx(Decimal(110) - stop_distance)
    assert stop_distance == pytest.approx(Decimal(37) / 14 * 2)
    assert bought.ledger_total("fee") == pytest.approx(Decimal("-0.999999"))

    assert bought.evaluate()["action"] == "already_processed"
    assert (bought.count(Signal), bought.count(TradeOrder)) == (1, 1)


@pytest.mark.parametrize(
    "bar_open,fills_at_stop",
    [(108, True), (103, False)],
    ids=["touched-inside-the-bar", "gapped-through"],
)
def test_a_bar_that_reaches_the_stop_closes_the_position(bought, bar_open, fills_at_stop) -> None:
    stop = bought.position().stop_price
    bought.bar(bar_open, 109, 103, 108)

    assert bought.evaluate()["action"] == "hold"

    position = bought.position()
    ((_, _, price),) = bought.orders()[1:]
    assert price == (stop if fills_at_stop else Decimal(bar_open))
    assert (position.status, bought.orders()[1][:2]) == ("closed", ("sell", "stop"))
    assert bought.ledger_total("realized_pnl") == pytest.approx((price - 110) * Decimal("9.0909"))
    assert "protective_exit.stop_loss" in bought.audit_actions()


def test_a_close_below_the_exit_channel_closes_the_position_without_the_risk_gate(bought) -> None:
    for _ in range(20):
        bought.bar(120, 121, 119, 120)
    bought.bar(119, 119, 114, 115)  # below the last 20 lows, far above the stop

    assert bought.evaluate()["action"] == "close_only"

    assert bought.position().status == "closed"
    assert bought.orders()[1] == ("sell", "dote-close", Decimal(115))
    assert bought.ledger_total("realized_pnl") == pytest.approx(Decimal(5) * Decimal("9.0909"))
    assert bought.count(RiskDecision) == 1  # only the entry was gated
    assert "dote_gate.close_only" in bought.audit_actions()


def test_a_paused_bot_buys_nothing_but_is_still_stopped_out(world) -> None:
    world.breakout()
    world.start()
    bot_lifecycle.pause_bot(world.db, world.bot)

    assert world.evaluate()["reason"] == "bot_paused_no_new_entries"
    assert world.orders() == []

    world.trade("buy")
    world.position().stop_price = Decimal(105)
    world.db.commit()
    world.bar(108, 109, 104, 108)
    world.evaluate()

    assert world.position().status == "closed"
    assert world.orders()[1] == ("sell", "stop", Decimal(105))


def test_a_failure_part_way_leaves_nothing_and_the_next_poll_retries(world, monkeypatch) -> None:
    """It fails after the order and its fill are written, so no stage before may have committed."""
    world.breakout()
    world.start()
    with monkeypatch.context() as patch:

        def broken(*args, **kwargs):
            raise RuntimeError("the stop could not be recorded")

        patch.setattr(bot_evaluation, "_set_entry_stop", broken)
        with pytest.raises(RuntimeError):
            world.evaluate()

    assert (world.count(Signal), world.count(RiskDecision), world.count(TradeOrder)) == (0, 0, 0)
    assert world.ledger_total("fee") == 0
    assert world.evaluate()["action"] == "opened"


def test_four_losses_lock_the_account_until_an_owner_releases_it(world) -> None:
    long_ago = datetime.now(UTC) - BAR * 200
    world.bar(100, 100, 100, 100, close_time=long_ago)
    for _ in range(4):
        world.bar(100, 100, 100, 100)
        world.trade("buy")
        world.bar(99, 99, 99, 99)
        world.trade("sell")
    world.breakout()
    world.start()

    assert world.evaluate()["action"] == "denied"
    (halt,) = world.active_halts()
    assert (halt.reason_code, halt.scope_type, halt.scope_id, halt.level) == (
        "consecutive_loss_limit",
        "account",
        world.account.id,
        "entry_halted",
    )
    announced = world.db.scalar(
        select(func.count())
        .select_from(SystemEvent)
        .where(SystemEvent.workspace_id == world.workspace_id)
    )
    assert announced == 1

    trading_halt.release_lock(world.db, halt, released_by=world.owner.id, now=datetime.now(UTC))
    world.db.commit()
    world.bar(110, 110, 108, 109)
    world.bar(109, 121, 109, 120)  # a second breakout, after the release

    assert world.evaluate()["action"] == "opened"  # the losses before the release do not count
    assert world.active_halts() == []


def test_an_account_halt_turns_an_allowed_entry_into_a_recorded_skip(world) -> None:
    world.breakout()
    world.start()
    trading_halt.activate_or_escalate(
        world.db,
        trading_halt.HaltScope(world.workspace_id, "account", world.account.id),
        reason_code="ledger_mismatch",
        level="emergency_stopped",
    )
    world.db.commit()

    assert world.evaluate()["action"] == "halted"

    assert (world.count(Signal), world.count(RiskDecision), world.count(TradeOrder)) == (1, 1, 0)


def test_an_emergency_stop_closes_the_position_stops_the_bot_and_keeps_it_stopped(bought) -> None:
    result = emergency_stop.emergency_stop_bot(
        bought.db, bought.bot, requested_by=bought.owner.id, close_positions=True, reason="test"
    )

    assert (result.stopped_bot_ids, result.close_failures) == ([bought.bot.id], [])
    assert bought.position().status == "closed"
    assert bought.orders()[1] == ("sell", "emergency-close", Decimal(110))
    assert [(h.reason_code, h.level) for h in bought.active_halts()] == [
        ("user_emergency_stop", "emergency_stopped")
    ]
    assert "trading_halt.user_emergency_stop" in bought.audit_actions()
    assert bought.evaluate()["reason"] == "bot_not_active"
    with pytest.raises(bot_lifecycle.BotLifecycleError) as refused:
        bot_lifecycle.start_bot(bought.db, bought.bot)
    assert refused.value.code == "startup_validation_failed_emergency_stop"


def test_a_bot_is_not_started_on_stale_prices(world) -> None:
    world.breakout(ended=datetime.now(UTC) - timedelta(days=3))

    with pytest.raises(bot_lifecycle.BotLifecycleError) as refused:
        world.start()

    assert refused.value.code == "startup_validation_failed_data_freshness"


def test_a_denial_at_the_normal_limit_shows_its_reason_and_halts_nothing(world) -> None:
    # Three bars late: over the normal limit of two, within the hard limit of five.
    world.breakout(ended=datetime.now(UTC) - BAR * 3)
    world.start()

    assert world.evaluate()["action"] == "denied"

    (entry,) = decision_history.list_decisions(
        world.db,
        world.workspace_id,
        world.bot,
        outcomes=[],
        from_time=None,
        to_time=None,
        limit=10,
    ).items
    assert entry.risk_reason_code == "initial_threshold_breach"
    (check,) = entry.failed_checks
    assert check.name == "data_delay" and set(check.detail) == {"bars"}
    assert world.active_halts() == []


def _stop(world) -> None:
    bot_lifecycle.stop_bot(world.db, world.bot)


def _emergency_stop_keeping_the_position(world) -> None:
    emergency_stop.emergency_stop_bot(
        world.db, world.bot, requested_by=world.owner.id, close_positions=False, reason="test"
    )


def _fail(world) -> None:
    bot_lifecycle.fail_bot(world.db, world.bot, error_type="RuntimeError", consecutive_failures=5)


@pytest.mark.parametrize(
    "end_the_bot",
    [_stop, _emergency_stop_keeping_the_position, _fail],
    ids=["stopped", "emergency-stopped", "failed"],
)
def test_a_bot_that_no_longer_runs_is_still_stopped_out(bought, end_the_bot) -> None:
    end_the_bot(bought)
    state = bought.bot.actual_state
    stop = bought.position().stop_price
    bought.bar(108, 109, 103, 108)

    bot_execution_loop.close_stopped_bots_at_stop(bought.db)

    assert bought.position().status == "closed"
    assert bought.orders()[1] == ("sell", "stop", stop)
    assert "protective_exit.stop_loss" in bought.audit_actions()
    assert (bought.bot.actual_state, bought.count(Signal)) == (state, 1)  # nothing evaluated


def test_a_stopped_bot_acts_on_nothing_but_its_stop(bought) -> None:
    _stop(bought)
    for _ in range(20):
        bought.bar(120, 121, 119, 120)
    bought.bar(119, 119, 114, 115)  # a running bot would close here on the strategy's signal

    bot_execution_loop.close_stopped_bots_at_stop(bought.db)

    assert bought.position().status == "open"
    assert (bought.count(Signal), bought.count(TradeOrder)) == (1, 1)


def _is_among(world, condition) -> bool:
    return world.bot.id in world.db.scalars(select(TradingBot.id).where(condition)).all()


def _stalled(world) -> list[str]:
    status = system_status.build_system_status(
        world.db,
        world.workspace_id,
        now=datetime.now(UTC),
        trading_stale_after=timedelta(minutes=5),
        market_data_overdue_after=timedelta(minutes=5),
    ).trading_worker
    assert status.status == ("stalled" if status.stalled_bots else "idle")
    return status.stalled_bots


def _silence(world) -> None:
    world.run.heartbeat_at = datetime.now(UTC) - timedelta(hours=1)
    world.db.commit()


def test_a_stopped_bot_is_watched_only_while_it_holds_a_position(bought) -> None:
    _stop(bought)
    _silence(bought)

    assert _is_among(bought, stop_monitoring.watched())  # so its prices are still fetched
    assert _stalled(bought) == [bought.bot.name]  # nobody has checked the stop for an hour

    bot_execution_loop.close_stopped_bots_at_stop(bought.db)  # no bar has reached the stop
    assert (bought.position().status, _stalled(bought)) == ("open", [])

    bought.bar(108, 109, 103, 108)
    bot_execution_loop.close_stopped_bots_at_stop(bought.db)
    _silence(bought)

    assert not _is_among(bought, stop_monitoring.watched())
    assert _stalled(bought) == []
    assert (
        worker_watchdog.find_stalled_bots(
            bought.db,
            now=datetime.now(UTC),
            stale_after=timedelta(minutes=5),
            workspace_id=bought.workspace_id,
        )
        == []
    )


def test_a_running_bot_on_the_same_position_looks_after_it_alone(bought) -> None:
    _stop(bought)
    assert _is_among(bought, stop_monitoring.stopped_but_holding())
    other = create_approved_bot(
        bought.db,
        bought.workspace_id,
        bought.account,
        bought.instrument,
        bot_name="second",
    )

    bot_lifecycle.start_bot(bought.db, other)

    assert not _is_among(bought, stop_monitoring.stopped_but_holding())


def test_a_stop_check_that_fails_keeps_the_position_and_shows_as_stalled(
    bought, monkeypatch
) -> None:
    _stop(bought)
    _silence(bought)

    def broken(*args, **kwargs):
        raise RuntimeError("no price")

    monkeypatch.setattr(bot_evaluation, "_close_at_stop", broken)

    assert bot_execution_loop.close_stopped_bots_at_stop(bought.db) == 0
    assert bought.position().status == "open"
    assert _stalled(bought) == [bought.bot.name]
