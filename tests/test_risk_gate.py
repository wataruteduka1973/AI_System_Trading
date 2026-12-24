from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from app.models.instruments import Instrument
from app.models.market_data import Candle
from app.models.strategy import RiskProfileVersion, Signal, TradingBot, TradingHalt
from app.models.trading import TradingAccount
from app.trading.application import risk_gate as gate


def _instrument(**overrides: object) -> Instrument:
    defaults: dict[str, object] = dict(
        id=uuid4(),
        exchange_id=uuid4(),
        market_id=uuid4(),
        symbol="USD_JPY",
        base_asset="USD",
        quote_asset="JPY",
        price_scale=3,
        quantity_scale=0,
        tick_size=Decimal("0.001"),
        step_size=Decimal("1"),
        min_quantity=None,
        max_quantity=None,
    )
    defaults.update(overrides)
    return Instrument(**defaults)


def _candle(close: Decimal, i: int, high=None, low=None) -> Candle:
    t = datetime(2026, 9, 20, tzinfo=UTC) + timedelta(minutes=i)
    return Candle(
        id=uuid4(),
        instrument_id=uuid4(),
        timeframe="1m",
        open_time=t,
        close_time=t + timedelta(minutes=1),
        open=close,
        high=high if high is not None else close,
        low=low if low is not None else close,
        close=close,
        source="test",
        is_final=True,
    )


# ---- pure/near-pure helpers ----


def test_decimal_reads_string_rule_values() -> None:
    assert gate._decimal({"x": "0.5"}, "x") == Decimal("0.5")


def test_fee_buffer_per_unit_oanda_is_zero() -> None:
    assert gate._fee_buffer_per_unit(
        "oanda", Decimal("150"), gate.CONSERVATIVE_V1_RULES
    ) == Decimal(0)


def test_fee_buffer_per_unit_binance_is_price_times_rate() -> None:
    result = gate._fee_buffer_per_unit("binance", Decimal("1000000"), gate.CONSERVATIVE_V1_RULES)
    assert result == Decimal("1000000") * Decimal("0.001")


def test_fee_buffer_per_unit_unsupported_exchange_raises() -> None:
    with pytest.raises(gate.RiskGateError) as exc:
        gate._fee_buffer_per_unit("dydx", Decimal("1"), gate.CONSERVATIVE_V1_RULES)
    assert exc.value.code == "unsupported_exchange"


def test_stop_distance_uses_the_largest_component_oanda() -> None:
    instrument = _instrument(tick_size=Decimal("0.001"))
    # ATR component and spread component both small; broker-min placeholder wins.
    candles = [_candle(Decimal("150"), i) for i in range(20)]
    result = gate._stop_distance(
        "oanda", instrument, candles, Decimal("0.01"), gate.CONSERVATIVE_V1_RULES
    )
    assert result == instrument.tick_size * Decimal(50)


def test_stop_distance_binance_has_no_broker_minimum_component() -> None:
    instrument = _instrument()
    candles = [_candle(Decimal("150"), i) for i in range(20)]
    # Flat candles -> ATR=0, so spread*3 should be the only nonzero component.
    result = gate._stop_distance(
        "binance", instrument, candles, Decimal("100"), gate.CONSERVATIVE_V1_RULES
    )
    assert result == Decimal("100") * Decimal("3.0")


# ---- evaluate_signal: deny paths ----


def _signal() -> Signal:
    return Signal(
        id=uuid4(),
        workspace_id=uuid4(),
        bot_run_id=uuid4(),
        candle_id=uuid4(),
        strategy_version_id=uuid4(),
        action="buy",
        rationale={},
        input_checksum="x",
    )


def _account() -> TradingAccount:
    return TradingAccount(id=uuid4(), workspace_id=uuid4(), mode="paper", base_currency="JPY")


def _bot(timeframe="1m") -> TradingBot:
    return TradingBot(
        id=uuid4(),
        workspace_id=uuid4(),
        name="bot",
        execution_mode="paper",
        strategy_mode="technical",
        connection_id=uuid4(),
        account_id=uuid4(),
        instrument_id=uuid4(),
        timeframe=timeframe,
        strategy_version_id=uuid4(),
        risk_profile_version_id=uuid4(),
    )


def _risk_profile_version() -> RiskProfileVersion:
    return RiskProfileVersion(
        id=uuid4(),
        risk_profile_id=uuid4(),
        version=1,
        rules=gate.CONSERVATIVE_V1_RULES,
        checksum="x",
        status="approved",
    )


def test_evaluate_signal_rejects_non_buy_sell_action() -> None:
    db = MagicMock()
    signal = _signal()
    signal.action = "hold"
    with pytest.raises(gate.RiskGateError) as exc:
        gate.evaluate_signal(
            db, signal, _account(), _instrument(), _bot(), _risk_profile_version(), "oanda"
        )
    assert exc.value.code == "invalid_signal_action"


def test_evaluate_signal_denies_with_no_equity() -> None:
    db = MagicMock()
    instrument = _instrument()
    candles = [_candle(Decimal("150"), i) for i in range(20)]
    # _recent_final_candles -> db.scalars(...).all(); everything else via db.scalar/db.get
    db.scalars.return_value.all.return_value = candles
    db.get.return_value = None  # no InstrumentSpread row -> spread=0
    # value_account: _open_position_valuation (position=None) then _cash_balance (0)
    db.scalar.side_effect = [None, Decimal("0")]

    result = gate.evaluate_signal(
        db, _signal(), _account(), instrument, _bot(), _risk_profile_version(), "oanda"
    )
    assert result.decision.outcome == "deny"
    assert result.approved_quantity is None
    assert result.decision.rule_results["equity"]["passed"] is False


# ---- _evaluate_conservative_v1 (pure) ----
#
# Unit 2 (docs/plans/horizon4-lite-backtest.md): these exercise the extracted pure
# function directly with a hand-built RiskState, no Session/MagicMock involved --
# exactly the shape a future backtest replay harness would call it with.


def _state(**overrides: object) -> gate.RiskState:
    now = datetime(2026, 9, 20, 12, 0, tzinfo=UTC)
    defaults: dict[str, object] = dict(
        signal_action="buy",
        now=now,
        rules=gate.CONSERVATIVE_V1_RULES,
        exchange_code="oanda",
        instrument=_instrument(),
        market_price=Decimal("150"),
        latest_candle_close_time=now,
        bar_seconds=60,
        stop_distance=Decimal("10"),
        expected_slippage=Decimal(0),
        fee_buffer_per_unit=Decimal(0),
        equity=Decimal("1000000"),
        available_cash=Decimal("1000000"),
        existing_open_risk=Decimal(0),
        has_open_position=False,
        existing_position_quantity=Decimal(0),
        day_start_equity=None,
        week_start_equity=None,
        peak_equity=None,
        consecutive_losses=0,
        minutes_since_last_order=None,
    )
    defaults.update(overrides)
    return gate.RiskState(**defaults)


def test_evaluate_conservative_v1_allows_a_healthy_signal() -> None:
    result = gate._evaluate_conservative_v1(_state())
    assert result.outcome == "allow"
    assert result.approved_quantity == Decimal("500")
    assert result.reason_code is None


def test_reward_risk_is_recorded_as_not_applicable_and_never_decides() -> None:
    """Entries have a stop but no profit target, so there is no ratio to judge; the gate
    must say so instead of passing a constant."""
    result = gate._evaluate_conservative_v1(_state())
    check = result.rule_results["reward_risk"]
    assert check["applicable"] is False
    assert check["passed"] is True
    assert "ratio" not in check


def test_evaluate_conservative_v1_is_a_pure_function_of_its_state() -> None:
    state = _state()
    first = gate._evaluate_conservative_v1(state)
    second = gate._evaluate_conservative_v1(state)
    assert first == second


def test_evaluate_conservative_v1_denies_on_order_interval_hard_breach() -> None:
    result = gate._evaluate_conservative_v1(_state(minutes_since_last_order=Decimal("0.5")))
    assert result.outcome == "deny"
    assert result.approved_quantity is None
    assert result.reason_code == "hard_limit_breach"
    assert result.rule_results["order_interval"]["passed"] is False


def test_evaluate_conservative_v1_denies_binance_sell_with_no_open_position() -> None:
    result = gate._evaluate_conservative_v1(
        _state(exchange_code="binance", signal_action="sell", has_open_position=False)
    )
    assert result.outcome == "deny"
    assert result.rule_results["binance_no_short"]["passed"] is False


def test_evaluate_conservative_v1_allows_binance_sell_that_closes_a_position() -> None:
    result = gate._evaluate_conservative_v1(
        _state(exchange_code="binance", signal_action="sell", has_open_position=True)
    )
    assert result.rule_results["binance_no_short"]["passed"] is True


def test_evaluate_conservative_v1_binance_btc_cap_includes_existing_position() -> None:
    """Regression test (/code-review finding): the BTC holding cap check used to
    compare only the *new* order's notional against the cap, ignoring any BTC
    already held -- an existing position plus a within-limits new order could
    together breach the cap without either individually tripping it (e.g. an
    existing 20%-of-equity holding plus a fresh 10% buy, each fine alone, would
    total 30% against a 25% cap). Here: equity=1,000,000, market_price=150 ->
    the default state's own risk sizing approves a 500-unit (75,000 notional)
    buy; adding an existing 1,400-unit (210,000 notional) position brings the
    total to 285,000, over the 25% (250,000) cap."""
    result = gate._evaluate_conservative_v1(
        _state(exchange_code="binance", existing_position_quantity=Decimal("1400"))
    )
    assert result.outcome == "deny"
    assert result.rule_results["binance_btc_holding_cap"]["passed"] is False


def test_evaluate_conservative_v1_binance_btc_cap_lets_a_sell_reduce_holdings() -> None:
    """A sell should never itself be blocked by the cap it is shrinking
    exposure towards -- confirms the fix's buy/sell direction handling."""
    result = gate._evaluate_conservative_v1(
        _state(
            exchange_code="binance",
            signal_action="sell",
            has_open_position=True,
            existing_position_quantity=Decimal("1400"),
        )
    )
    assert result.rule_results["binance_btc_holding_cap"]["passed"] is True


def test_evaluate_conservative_v1_adjusts_quantity_down_to_broker_limit() -> None:
    small_max = _instrument(max_quantity=Decimal("100"))
    result = gate._evaluate_conservative_v1(_state(instrument=small_max))
    assert result.outcome == "allow_with_adjustment"
    assert result.approved_quantity == Decimal("100")


def test_binance_order_limit_is_a_share_of_available_cash_not_equity() -> None:
    # Holding BTC: equity (cash + BTC at market) is 1,000,000 but only 400,000 JPY
    # is actually available to spend -- the 10% order limit applies to the latter.
    result = gate._evaluate_conservative_v1(
        _state(
            exchange_code="binance",
            equity=Decimal("1000000"),
            available_cash=Decimal("400000"),
            has_open_position=True,
        )
    )
    quantity_calculation = result.rule_results["quantity_calculation"]
    assert isinstance(quantity_calculation, dict)
    assert Decimal(quantity_calculation["broker_limit_quantity"]) == (
        Decimal("400000") * Decimal("0.10") / Decimal("150")
    )


# ---- _sync_trading_halts ----
#
# ADR 0004 / docs/plans/trading-halt-mvp.md Unit B: db.scalar is mocked to return
# None (no pre-existing active halt for either scope) unless a test says otherwise,
# so any db.add call in these tests unambiguously means a *new* halt was created.


def _passing_rule_results(**overrides: dict[str, object]) -> dict[str, object]:
    defaults: dict[str, object] = {
        "data_delay": {"passed": True},
        "daily_loss": {"passed": True},
        "weekly_loss": {"passed": True},
        "peak_drawdown": {"passed": True},
    }
    defaults.update(overrides)
    return defaults


def _pure_result(rule_results: dict[str, object]) -> gate.PureRiskResult:
    return gate.PureRiskResult(
        rule_results=rule_results, outcome="allow", approved_quantity=Decimal("1"), reason_code=None
    )


def _added_halt(db: MagicMock) -> TradingHalt:
    (halt,) = [c.args[0] for c in db.add.call_args_list if isinstance(c.args[0], TradingHalt)]
    return halt


def test_sync_trading_halts_activates_bot_scoped_halt_on_data_delay_breach() -> None:
    db = MagicMock()
    db.scalar.return_value = None
    bot = _bot()
    account = _account()
    result = _pure_result(_passing_rule_results(data_delay={"passed": False}))

    gate._sync_trading_halts(db, bot, account, result, datetime.now(UTC))

    added = _added_halt(db)
    assert added.scope_type == "bot"
    assert added.scope_id == bot.id
    assert added.reason_code == "data_delay"
    assert added.level == "entry_halted"


def test_sync_trading_halts_activates_account_scoped_halt_on_daily_loss_breach() -> None:
    db = MagicMock()
    db.scalar.return_value = None
    bot = _bot()
    account = _account()
    result = _pure_result(_passing_rule_results(daily_loss={"passed": False}))

    gate._sync_trading_halts(db, bot, account, result, datetime.now(UTC))

    added = _added_halt(db)
    assert added.scope_type == "account"
    assert added.scope_id == account.id
    assert added.reason_code == "daily_loss_dd_limit"


def test_sync_trading_halts_requires_all_three_loss_dd_checks_to_pass_before_relaxing() -> None:
    db = MagicMock()

    bot = _bot()
    account = _account()
    existing = TradingHalt(
        id=uuid4(),
        workspace_id=account.workspace_id,
        scope_type="account",
        scope_id=account.id,
        level="entry_halted",
        reason_code="daily_loss_dd_limit",
        status="active",
    )
    # Call order matches _sync_trading_halts: data_delay scope lookup first (no
    # active halt there), then loss_dd scope lookup (the row under test).
    db.scalar.side_effect = [None, existing]
    # peak_drawdown still failing -> must not relax even though the other two pass.
    result = _pure_result(_passing_rule_results(peak_drawdown={"passed": False}))

    gate._sync_trading_halts(db, bot, account, result, datetime.now(UTC))

    assert existing.level == "entry_halted"  # unchanged, not relaxed


def test_sync_trading_halts_relaxes_when_all_checks_pass() -> None:
    db = MagicMock()

    bot = _bot()
    account = _account()
    existing = TradingHalt(
        id=uuid4(),
        workspace_id=bot.workspace_id,
        scope_type="bot",
        scope_id=bot.id,
        level="entry_halted",
        reason_code="data_delay",
        status="active",
    )
    # data_delay scope lookup returns the row under test; loss_dd scope lookup (no
    # active halt there) returns None, isolating this to the data_delay branch.
    db.scalar.side_effect = [existing, None]
    result = _pure_result(_passing_rule_results())

    gate._sync_trading_halts(db, bot, account, result, datetime.now(UTC))

    assert existing.level == "warning"


def test_spread_is_read_for_binance_as_well_as_oanda() -> None:
    from unittest.mock import MagicMock

    from app.models.market_data import InstrumentSpread

    db = MagicMock()
    db.get.return_value = InstrumentSpread(bid=Decimal("100.00"), ask=Decimal("100.05"))
    assert gate._spread(db, "binance", uuid4()) == Decimal("0.05")
    assert gate._spread(db, "oanda", uuid4()) == Decimal("0.05")
    assert gate._spread(db, "unknown", uuid4()) == Decimal(0)
    db.get.return_value = None
    assert gate._spread(db, "binance", uuid4()) == Decimal(0)


def _refused(result: gate.PureRiskResult) -> list[str]:
    return [name for name, rule in result.rule_results.items() if gate.refused_the_order(rule)]


_NOW = datetime(2026, 9, 20, 12, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    "overrides,check",
    [
        ({"day_start_equity": Decimal("1030000")}, "daily_loss"),
        ({"week_start_equity": Decimal("1050000")}, "weekly_loss"),
        ({"peak_equity": Decimal("1070000")}, "peak_drawdown"),
        ({"consecutive_losses": 4}, "consecutive_losses"),
        ({"minutes_since_last_order": Decimal(5)}, "order_interval"),
        ({"latest_candle_close_time": _NOW - timedelta(minutes=3)}, "data_delay"),
    ],
)
def test_a_denial_at_the_normal_limit_names_the_check(overrides, check) -> None:
    """Over the normal limit but not the hard one: the order is denied and the check is named,
    while `passed`, which raises trading halts, stays True."""
    result = gate._evaluate_conservative_v1(_state(**overrides))

    assert (result.outcome, result.reason_code) == ("deny", "initial_threshold_breach")
    assert _refused(result) == [check]
    assert result.rule_results[check]["passed"] is True


def test_open_risk_over_the_normal_limit_is_named_along_with_the_size_it_leaves() -> None:
    result = gate._evaluate_conservative_v1(_state(existing_open_risk=Decimal("20000")))

    assert result.outcome == "deny"
    assert _refused(result) == ["quantity_calculation", "all_open_risk"]


def test_an_allowed_order_has_no_reason_for_refusal() -> None:
    assert _refused(gate._evaluate_conservative_v1(_state())) == []
