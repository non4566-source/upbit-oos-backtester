"""Event-driven, long-only backtest engine for Upbit KRW spot markets.

Design choices that keep the numbers honest:

* signals are evaluated on a **closed** candle and filled at the **next**
  candle's open (no look-ahead),
* fees are charged on both sides and slippage moves the fill against you,
* stops are checked before targets inside the same candle (conservative),
* a BTC regime series can block entries in ``BEAR`` and results are reported
  per regime,
* position size is derived from the distance to the stop, so risk per trade
  is roughly constant.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from statistics import median
from typing import Mapping, Protocol, Sequence

from .metrics import Metrics, format_metrics, summarize
from .models import BacktestConfig, Candle, Regime, Trade
from .regime import align_regimes

class Strategy(Protocol):
    """A strategy is a callable evaluated on each closed candle."""

    def __call__(self, index: int, candles: Sequence[Candle]) -> bool:  # pragma: no cover - protocol
        ...


class BreakoutStrategy:
    """Donchian-style breakout with a volume confirmation filter.

    Enters long when the candle closes above the previous ``lookback`` highs
    and its volume is at least ``volume_multiplier`` times the median volume of
    the same window. Deliberately simple: it is a demo vehicle for the cost and
    regime plumbing, not a money printer.
    """

    def __init__(self, lookback: int = 20, volume_multiplier: float = 1.5) -> None:
        if lookback < 2:
            raise ValueError("lookback must be >= 2")
        if volume_multiplier <= 0:
            raise ValueError("volume_multiplier must be positive")
        self.lookback = lookback
        self.volume_multiplier = volume_multiplier

    @property
    def warmup(self) -> int:
        return self.lookback

    def __call__(self, index: int, candles: Sequence[Candle]) -> bool:
        if index < self.lookback:
            return False
        window = candles[index - self.lookback : index]
        prior_high = max(c.high for c in window)
        volumes = [c.volume for c in window]
        typical_volume = median(volumes)
        candle = candles[index]
        if typical_volume <= 0:
            return False
        return candle.close > prior_high and candle.volume >= self.volume_multiplier * typical_volume


@dataclass
class _OpenPosition:
    entry_index: int
    entry_time: datetime
    entry_price: float
    quantity: float
    stop_price: float
    take_profit_price: float
    entry_fee: float
    regime: Regime


@dataclass
class BacktestResult:
    config: BacktestConfig
    trades: list[Trade]
    equity_curve: list[tuple[datetime, float]]
    metrics: Metrics
    by_regime: dict[Regime, Metrics]
    final_equity: float

    def report(self) -> str:
        cfg = self.config
        lines = [
            "Backtest summary",
            f"  cost model      : fee {cfg.fee_rate * 100:.3f}%/side, slippage {cfg.slippage_bps:.1f} bps/side "
            f"= {cfg.round_trip_cost_pct:.2f}% round trip",
            f"  risk            : {cfg.risk_per_trade * 100:.2f}% equity to stop, "
            f"max position {cfg.max_position_pct * 100:.0f}%, stop {cfg.stop_loss_pct * 100:.2f}%, "
            f"target {cfg.take_profit_pct * 100:.2f}%, time stop {cfg.max_hold_bars} bars",
            "",
            format_metrics(self.metrics, "All trades"),
        ]
        if self.by_regime:
            lines.append("")
            lines.append("By regime (entries taken per regime)")
            for regime in (Regime.BULL, Regime.BEAR, Regime.UNKNOWN):
                if regime in self.by_regime:
                    m = self.by_regime[regime]
                    pf = "inf" if m.profit_factor == float("inf") else f"{m.profit_factor:.2f}"
                    lines.append(
                        f"  {regime.value:<7}: {m.trades:>4} trades, net {m.net_pnl:>12,.0f} KRW, "
                        f"PF {pf:>4}, win {m.win_rate:5.1f}%, expectancy {m.expectancy:>9,.0f} KRW"
                    )
        lines.append("")
        lines.append(f"  final equity    : {self.final_equity:,.0f} KRW")
        return "\n".join(lines)


class Backtester:
    """Runs a :class:`Strategy` over a candle series."""

    def __init__(self, config: BacktestConfig | None = None) -> None:
        self.config = config or BacktestConfig()

    # -- helpers ---------------------------------------------------------
    def _position_size(self, cash: float, fill_price: float) -> float:
        cfg = self.config
        equity = cash
        risk_cash = equity * cfg.risk_per_trade
        stop_distance = fill_price * cfg.stop_loss_pct
        qty = risk_cash / stop_distance
        qty = min(qty, equity * cfg.max_position_pct / fill_price)
        qty = min(qty, cash / (fill_price * (1 + cfg.fee_rate)))
        return max(qty, 0.0)

    def run(
        self,
        candles: Sequence[Candle],
        strategy: Strategy,
        regimes: Mapping[datetime, Regime] | Sequence[tuple[datetime, Regime]] | None = None,
    ) -> BacktestResult:
        if len(candles) < 2:
            raise ValueError("need at least two candles")

        cfg = self.config
        slip = cfg.slip

        if regimes is None:
            regime_by_bar: dict[datetime, Regime] = {c.timestamp: Regime.UNKNOWN for c in candles}
            filter_active = False
        else:
            regime_by_bar = align_regimes([c.timestamp for c in candles], regimes)
            filter_active = True

        cash = cfg.initial_cash
        position: _OpenPosition | None = None
        pending_entry = False
        trades: list[Trade] = []
        curve: list[tuple[datetime, float]] = []

        def close_position(index: int, price: float, reason: str, regime: Regime) -> None:
            nonlocal cash, position
            assert position is not None
            fill = price * (1 - slip)
            proceeds = position.quantity * fill * (1 - cfg.fee_rate)
            exit_fee = position.quantity * fill * cfg.fee_rate
            cost_basis = position.quantity * position.entry_price * (1 + cfg.fee_rate)
            pnl = proceeds - cost_basis
            cash += proceeds
            trades.append(
                Trade(
                    entry_time=position.entry_time,
                    exit_time=candles[index].timestamp,
                    entry_price=position.entry_price,
                    exit_price=fill,
                    quantity=position.quantity,
                    fee=position.entry_fee + exit_fee,
                    pnl=pnl,
                    return_pct=pnl / cost_basis * 100.0 if cost_basis else 0.0,
                    bars_held=max(0, index - position.entry_index),
                    exit_reason=reason,
                    regime=regime,
                )
            )
            position = None
            return None

        for i, bar in enumerate(candles):
            # 1) fill a pending entry at this candle's open
            if position is None and pending_entry:
                pending_entry = False
                regime = regime_by_bar.get(bar.timestamp, Regime.UNKNOWN)
                if not filter_active or regime in cfg.allowed_regimes:
                    fill = bar.open * (1 + slip)
                    qty = self._position_size(cash, fill)
                    if qty * fill >= cfg.min_notional:
                        qty = round(qty, 8)
                        entry_fee = qty * fill * cfg.fee_rate
                        cash -= qty * fill + entry_fee
                        position = _OpenPosition(
                            entry_index=i,
                            entry_time=bar.timestamp,
                            entry_price=fill,
                            quantity=qty,
                            stop_price=fill * (1 - cfg.stop_loss_pct),
                            take_profit_price=fill * (1 + cfg.take_profit_pct),
                            entry_fee=entry_fee,
                            regime=regime,
                        )

            # 2) manage the open position inside this candle
            if position is not None:
                regime = position.regime
                if bar.open <= position.stop_price:
                    close_position(i, bar.open, "stop_loss", regime)
                elif bar.low <= position.stop_price:
                    close_position(i, position.stop_price, "stop_loss", regime)
                elif bar.open >= position.take_profit_price:
                    close_position(i, bar.open, "take_profit", regime)
                elif bar.high >= position.take_profit_price:
                    close_position(i, position.take_profit_price, "take_profit", regime)
                elif i - position.entry_index >= cfg.max_hold_bars:
                    close_position(i, bar.close, "time_stop", regime)

            # 3) evaluate the signal on the closed candle for the next open
            if position is None and i + 1 < len(candles) and strategy(i, candles):
                next_regime = regime_by_bar.get(candles[i + 1].timestamp, Regime.UNKNOWN)
                if not filter_active or next_regime in cfg.allowed_regimes:
                    pending_entry = True

            mark = cash + (position.quantity * bar.close if position else 0.0)
            curve.append((bar.timestamp, mark))

        # 4) close anything still open on the final close
        if position is not None:
            close_position(len(candles) - 1, candles[-1].close, "end_of_data", position.regime)
            curve[-1] = (candles[-1].timestamp, cash)

        metrics = summarize(trades, cfg.initial_cash, [v for _, v in curve])

        by_regime: dict[Regime, Metrics] = {}
        for regime in (Regime.BULL, Regime.BEAR, Regime.UNKNOWN):
            bucket = [t for t in trades if t.regime is regime]
            if bucket:
                by_regime[regime] = summarize(bucket, cfg.initial_cash)

        return BacktestResult(
            config=cfg,
            trades=trades,
            equity_curve=curve,
            metrics=metrics,
            by_regime=by_regime,
            final_equity=curve[-1][1] if curve else cfg.initial_cash,
        )
