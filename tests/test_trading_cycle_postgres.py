"""The paper bot's evaluation cycle against a real PostgreSQL: the approved strategy, the Risk
Gate, the order flow and ledger, stop-loss, halts and the emergency stop, none of them stubbed.
This is the path that decides what a bot buys and sells.

Bars are 4h. The market is flat at 100 (high 101, low 99) until a bar closes at 110, which is a
55-bar breakout. Bars added after an entry close in the future, because a stop is only checked on
bars that closed after the position was opened."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from app.models.audit import AuditLog, SystemEvent
from app.models.connections import Exchange, ExchangeConnection, Market
from app.models.instruments import Instrument
from app.models.market_data import Candle
from app.models.strategy import RiskDecision, Signal, TradingHalt
from app.models.trading import Fill, LedgerEntry, TradeOrder, TradingAccount, TradingPosition
from app.models.workspace import AppUser, Workspace
from app.trading.application import (
    account_funding,
    bot_evaluation,
    bot_lifecycle,
    emergency_stop,
    order_flow,
    trading_halt,
)
from app.trading.application.bot_evaluation import evaluate_bot_on_latest_bar
from app.trading.application.paper_provisioning import create_approved_bot
from sqlalchemy import func, select

import postgres_support

pytestmark = postgres_support.marks

BAR = timedelta(hours=4)
DEPOSIT = Decimal(10000)


@pytest.fixture(scope="module")
def sessions():
    yield from postgres_support.scratch_sessions()


class World:
    """One workspace with one bot on its own instrument and paper account."""

    def __init__(self, db) -> None:
        self.db = db
        exchange = db.scalar(select(Exchange).where(Exchange.code == "binance"))
        market = db.scalar(select(Market).where(Market.code == "crypto_spot"))
        workspace = Workspace(name=f"cycle-{uuid4().hex[:8]}")
        self.owner = AppUser(
            email=f"{uuid4().hex}@example.com", display_name="Owner", status="active"
        )
        db.add_all([workspace, self.owner])
        db.flush()
        now = datetime.now(UTC)
        connection = ExchangeConnection(
            workspace_id=workspace.id,
            exchange_id=exchange.id,
            label="cycle",
            environment="testnet",
            api_base_url="https://example.invalid",
            status="verified",
            secret_ref=f"local-encrypted://{uuid4().hex}",
            last_verified_at=now,
            credentials_updated_at=now,
        )
        self.instrument = Instrument(
            exchange_id=exchange.id,
            market_id=market.id,
            symbol=f"C{uuid4().hex[:7].upper()}",
            base_asset="BTC",
            quote_asset="USDT",
            price_scale=2,
            quantity_scale=4,
            tick_size=Decimal("0.01"),
            step_size=Decimal("0.0001"),
        )
        db.add_all([connection, self.instrument])
        db.flush()
        self.account = TradingAccount(
            workspace_id=workspace.id,
            connection_id=connection.id,
            mode="paper",
            base_currency="USDT",
        )
        db.add(self.account)
        db.flush()
        account_funding.seed_paper_deposit(db, self.account, amount=DEPOSIT, asset="USDT")
        db.commit()
        self.workspace_id = workspace.id
        self.bot = create_approved_bot(
            db, workspace.id, self.account, self.instrument, bot_name="cycle-bot"
        )
        self.run = None
        self.last_close = None

    # ---- market data ----

    def bar(self, open_, high, low, close, *, close_time=None) -> None:
        """Appends one 4h bar after the previous one."""
        close_time = close_time or self.last_close + BAR
        self.db.add(
            Candle(
                instrument_id=self.instrument.id,
                timeframe="4h",
                open_time=close_time - BAR,
                close_time=close_time,
                open=Decimal(open_),
                high=Decimal(high),
                low=Decimal(low),
                close=Decimal(close),
                source="test",
                is_final=True,
            )
        )
        self.db.commit()
        self.last_close = close_time

    def breakout(self, *, ended=None) -> None:
        """60 flat bars and then the bar that closes above them, the last closing just now."""
        ended = ended or datetime.now(UTC) - timedelta(minutes=1)
        for index in range(60):
            self.bar(100, 101, 99, 100, close_time=ended - BAR * (60 - index))
        self.bar(100, 111, 100, 110, close_time=ended)

    # ---- actions ----

    def start(self) -> None:
        self.run = bot_lifecycle.start_bot(self.db, self.bot)

    def evaluate(self) -> dict:
        return evaluate_bot_on_latest_bar(self.db, self.bot, self.run)

    def trade(self, side: str, quantity: str = "1") -> None:
        order_flow.place_order(
            self.db,
            order_flow.PlaceOrderCommand(
                workspace_id=self.workspace_id,
                account_id=self.account.id,
                instrument_id=self.instrument.id,
                side=side,
                order_type="market",
                quantity=Decimal(quantity),
                client_order_id=f"test-{uuid4().hex[:12]}",
            ),
        )

    # ---- what was recorded ----

    def position(self) -> TradingPosition:
        return self.db.scalar(
            select(TradingPosition)
            .where(TradingPosition.account_id == self.account.id)
            .order_by(TradingPosition.opened_at.desc())
            .limit(1)
        )

    def orders(self) -> list[tuple[str, str, Decimal]]:
        """(side, why, fill price), oldest first; "why" is the client order id's prefix."""
        rows = self.db.execute(
            select(TradeOrder.side, TradeOrder.client_order_id, Fill.price)
            .join(Fill, Fill.order_id == TradeOrder.id)
            .where(TradeOrder.account_id == self.account.id)
            .order_by(TradeOrder.created_at)
        ).all()
        return [(side, why.rsplit("-", 1)[0], price) for side, why, price in rows]

    def count(self, model) -> int:
        statement = select(func.count()).select_from(model)
        if model is Signal:
            statement = statement.where(Signal.workspace_id == self.workspace_id)
        elif model is RiskDecision:
            statement = statement.join(Signal).where(Signal.workspace_id == self.workspace_id)
        else:
            statement = statement.where(model.account_id == self.account.id)
        return self.db.scalar(statement)

    def ledger_total(self, entry_type: str) -> Decimal:
        return self.db.scalar(
            select(func.coalesce(func.sum(LedgerEntry.amount), 0)).where(
                LedgerEntry.account_id == self.account.id, LedgerEntry.entry_type == entry_type
            )
        )

    def audit_actions(self) -> set[str]:
        return set(
            self.db.scalars(
                select(AuditLog.action).where(AuditLog.workspace_id == self.workspace_id)
            )
        )

    def active_halts(self) -> list[TradingHalt]:
        return list(
            self.db.scalars(
                select(TradingHalt).where(
                    TradingHalt.workspace_id == self.workspace_id, TradingHalt.status == "active"
                )
            )
        )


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
