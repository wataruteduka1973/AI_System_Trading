"""One workspace with a paper bot on the approved strategy, for the tests that need a real
PostgreSQL (see `postgres_support`). Bars are 4h; the market is flat at 100 until a bar closes
at 110, which is a 55-bar breakout."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

from app.models.audit import AuditLog
from app.models.connections import Exchange, ExchangeConnection, Market
from app.models.instruments import Instrument
from app.models.market_data import Candle
from app.models.strategy import RiskDecision, Signal, TradingHalt
from app.models.trading import Fill, LedgerEntry, TradeOrder, TradingAccount, TradingPosition
from app.models.workspace import AppUser, Workspace
from app.trading.application import account_funding, bot_lifecycle, order_flow
from app.trading.application.bot_evaluation import evaluate_bot_on_latest_bar
from app.trading.application.paper_provisioning import create_approved_bot
from sqlalchemy import func, select

BAR = timedelta(hours=4)
DEPOSIT = Decimal(10000)


class World:
    """One workspace with one bot on its own instrument and paper account."""

    def __init__(self, db, bot_name: str = "cycle-bot") -> None:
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
            db, workspace.id, self.account, self.instrument, bot_name=bot_name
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
