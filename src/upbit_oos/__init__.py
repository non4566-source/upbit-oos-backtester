"""upbit-oos-backtester: cost-aware OOS backtesting for Upbit KRW spot."""

from .engine import Backtester, BacktestResult, BreakoutStrategy
from .metrics import Metrics, max_drawdown, summarize
from .models import BacktestConfig, Candle, Regime, Trade
from .regime import align_regimes, classify_candles, ema, regime_map

__version__ = "0.1.0"

__all__ = [
    "Backtester",
    "BacktestResult",
    "BacktestConfig",
    "BreakoutStrategy",
    "Candle",
    "Metrics",
    "Regime",
    "Trade",
    "align_regimes",
    "classify_candles",
    "ema",
    "max_drawdown",
    "regime_map",
    "summarize",
    "__version__",
]
