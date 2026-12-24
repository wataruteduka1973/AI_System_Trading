"""The candidate signal generators compared by the research scripts
(`scripts/research/run_walk_forward_report.py`, `scripts/research/compare_exit_policies.py`),
keyed by the name those scripts print. Each entry fixes its parameters up
front -- see each module's docstring for why they are textbook values chosen
before looking at results, not tuned ones.

This list only drives the research scripts. Which strategies a live/paper bot
can run is decided separately, from its stored strategy definition, by
`live_strategies.resolve_live_strategy`.

The candidates that were evaluated and rejected (EMA crossover, RSI mean reversion, confluence
filters) were removed; their results are in docs/plans/rolling-walk-forward.md and
confluence-filters.md, and their code in the git history.
"""

from collections.abc import Sequence

from app.models.market_data import Candle
from app.trading.application.backtest_replay import BacktestSignalGenerator
from app.trading.application.donchian_breakout_signal import generate_donchian_breakout_signal
from app.trading.application.dummy_signal import generate_dummy_signal
from app.trading.application.signal_action import SignalAction


def _donchian_55_20(candles: Sequence[Candle]) -> SignalAction:
    return generate_donchian_breakout_signal(candles, entry_period=55, exit_period=20)


RESEARCH_STRATEGIES: dict[str, BacktestSignalGenerator] = {
    "dummy_sma5": generate_dummy_signal,
    "donchian_20_10": generate_donchian_breakout_signal,
    "donchian_55_20": _donchian_55_20,
}
