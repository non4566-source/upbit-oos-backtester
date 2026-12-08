"""Core data models used across the backtester.

Everything here is intentionally dependency-free so the library stays light:
candles in, trades out.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum


class Regime(str, Enum):
    """Market regime derived from BTC trend filters."""

    BULL = "BULL"
    BEAR = "BEAR"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True, slots=True)
class Candle:
    """A single OHLCV candle.

    ``timestamp`` is the candle *open* time. Prices are in quote currency
    (KRW for Upbit's KRW markets).
    """

    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0

    def __post_init__(self) -> None:
        if min(self.open, self.high, self.low, self.close) <= 0:
            raise ValueError("candle prices must be positive")
        if self.high < max(self.open, self.close) or self.low > min(self.open, self.close):
            raise ValueError("candle high/low do not bracket open/close")
        if self.high < self.low:
            raise ValueError("candle high must be >= low")
        if self.volume < 0:
            raise ValueError("candle volume must be non-negative")


@dataclass(frozen=True, slots=True)
class Trade:
    """A completed round trip (spot only, long side)."""

    entry_time: datetime
    exit_time: datetime
    entry_price: float
    exit_price: float
    quantity: float
    fee: float
    pnl: float
    return_pct: float
    bars_held: int
    exit_reason: str
    regime: Regime

    @property
    def notional(self) -> float:
        """Gross entry notional, fees excluded."""
        return self.entry_price * self.quantity

    @property
    def is_win(self) -> bool:
        return self.pnl > 0

    @property
    def fees(self) -> float:
        """Alias kept for readability in reports (total round-trip fee)."""
        return self.fee


@dataclass(frozen=True, slots=True)
class BacktestConfig:
    """Execution assumptions.

    Defaults model a realistic retail setup on Upbit:

    * 0.05% fee per side (taker fee for KRW markets),
    * 5 bps of slippage per side, i.e. 0.20% round trip all-in.
    """

    initial_cash: float = 1_000_000.0
    fee_rate: float = 0.0005          # per side
    slippage_bps: float = 5.0         # per side, 1 bp = 0.01%
    risk_per_trade: float = 0.005     # fraction of equity risked to the stop
    max_position_pct: float = 0.50    # cap on notional / equity
    stop_loss_pct: float = 0.010      # 1.0% below fill
    take_profit_pct: float = 0.020    # 2.0% above fill
    max_hold_bars: int = 60           # time stop
    min_notional: float = 5_000.0     # Upbit KRW markets reject orders under 5,000 KRW
    allowed_regimes: tuple[Regime, ...] = (Regime.BULL,)

    def __post_init__(self) -> None:
        if self.initial_cash <= 0:
            raise ValueError("initial_cash must be positive")
        if not 0 <= self.fee_rate < 0.1:
            raise ValueError("fee_rate looks out of range")
        if self.slippage_bps < 0:
            raise ValueError("slippage_bps must be non-negative")
        if not 0 < self.risk_per_trade <= 1:
            raise ValueError("risk_per_trade must be in (0, 1]")
        if not 0 < self.max_position_pct <= 1:
            raise ValueError("max_position_pct must be in (0, 1]")
        if not 0 < self.stop_loss_pct < 1:
            raise ValueError("stop_loss_pct must be in (0, 1)")
        if not 0 < self.take_profit_pct:
            raise ValueError("take_profit_pct must be positive")
        if self.max_hold_bars < 1:
            raise ValueError("max_hold_bars must be >= 1")
        if self.min_notional < 0:
            raise ValueError("min_notional must be non-negative")

    @property
    def slip(self) -> float:
        """Slippage as a fraction (5 bps -> 0.0005)."""
        return self.slippage_bps / 10_000.0

    @property
    def round_trip_cost_pct(self) -> float:
        """All-in round-trip cost as a percentage, used in reports."""
        return (self.fee_rate * 2 + self.slip * 2) * 100.0
