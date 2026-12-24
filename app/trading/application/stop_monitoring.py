"""Which bots the trading worker watches (docs/decisions/0007-stop-loss-for-stopped-bots.md).

A running or paused bot is evaluated. A bot that is not (stopped, emergency-stopped, failed)
but still holds a position with a stop-loss is watched for that stop only: stopping a bot must
not leave its position unprotected. The price refresh, the evaluation loop and the worker
watchdog all use the conditions here, so they cannot disagree about who is watched.
"""

from sqlalchemy import ColumnElement, and_, exists, func, or_, select
from sqlalchemy.orm import aliased

from app.models.strategy import BotRun, TradingBot
from app.models.trading import TradingPosition

ACTIVE_STATES = ("running", "paused")


def stopped_but_holding() -> ColumnElement[bool]:
    """For a query over `TradingBot`: not evaluating, but its stop-loss still has to be watched.
    Excludes a position that an active bot on the same account and instrument looks after."""
    holds = exists(
        select(TradingPosition.id)
        .where(
            TradingPosition.account_id == TradingBot.account_id,
            TradingPosition.instrument_id == TradingBot.instrument_id,
            TradingPosition.status == "open",
            TradingPosition.stop_price.is_not(None),
        )
        .correlate(TradingBot)
    )
    other = aliased(TradingBot)
    looked_after = exists(
        select(other.id)
        .where(
            other.account_id == TradingBot.account_id,
            other.instrument_id == TradingBot.instrument_id,
            other.actual_state.in_(ACTIVE_STATES),
        )
        .correlate(TradingBot)
    )
    return and_(TradingBot.actual_state.not_in(ACTIVE_STATES), holds, ~looked_after)


def watched() -> ColumnElement[bool]:
    """For a query over `TradingBot`: needs fresh prices."""
    return or_(TradingBot.actual_state.in_(ACTIVE_STATES), stopped_but_holding())


def watched_run() -> ColumnElement[bool]:
    """For a query joining `TradingBot` to `BotRun`: the run whose heartbeat shows that the bot
    is being looked after -- the live run of an active bot, the last run of a stopped one."""
    last_started = (
        select(func.max(BotRun.started_at))
        .where(BotRun.bot_id == TradingBot.id)
        .correlate(TradingBot)
        .scalar_subquery()
    )
    return or_(
        and_(TradingBot.actual_state.in_(ACTIVE_STATES), BotRun.status.in_(ACTIVE_STATES)),
        and_(stopped_but_holding(), BotRun.started_at == last_started),
    )
