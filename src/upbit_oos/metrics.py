"""Performance metrics computed from a list of closed trades.

The goal is to make cost-aware, regime-split performance visible: most
"profitable" strategies die once fees, slippage and a bear market are added.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable, Sequence

from .models import Trade


@dataclass(frozen=True, slots=True)
class Metrics:
    trades: int = 0
    wins: int = 0
    losses: int = 0
    win_rate: float = 0.0
    gross_profit: float = 0.0
    gross_loss: float = 0.0
    net_pnl: float = 0.0
    profit_factor: float = 0.0
    expectancy: float = 0.0
    expectancy_pct: float = 0.0
    avg_win: float = 0.0
    avg_loss: float = 0.0
    payoff_ratio: float = 0.0
    total_return_pct: float = 0.0
    max_drawdown: float = 0.0
    max_drawdown_pct: float = 0.0
    fees_paid: float = 0.0
    best_trade: float = 0.0
    worst_trade: float = 0.0

    def as_dict(self) -> dict[str, float | int]:
        return {
            "trades": self.trades,
            "wins": self.wins,
            "losses": self.losses,
            "win_rate": self.win_rate,
            "net_pnl": self.net_pnl,
            "profit_factor": self.profit_factor,
            "expectancy": self.expectancy,
            "expectancy_pct": self.expectancy_pct,
            "payoff_ratio": self.payoff_ratio,
            "total_return_pct": self.total_return_pct,
            "max_drawdown": self.max_drawdown,
            "max_drawdown_pct": self.max_drawdown_pct,
            "fees_paid": self.fees_paid,
        }


def _profit_factor(gross_profit: float, gross_loss: float) -> float:
    if gross_loss == 0:
        return math.inf if gross_profit > 0 else 0.0
    return gross_profit / gross_loss


def max_drawdown(equity_curve: Sequence[float]) -> tuple[float, float]:
    """Largest peak-to-trough drop of an equity curve.

    Returns ``(absolute_drop, percent_drop)``. Percent is relative to the peak
    that started the drawdown.
    """

    if not equity_curve:
        return 0.0, 0.0
    peak = equity_curve[0]
    worst_abs = 0.0
    worst_pct = 0.0
    for value in equity_curve:
        if value > peak:
            peak = value
        drop = peak - value
        if drop > worst_abs:
            worst_abs = drop
            worst_pct = (drop / peak * 100.0) if peak > 0 else 0.0
    return worst_abs, worst_pct


def equity_curve_from_trades(trades: Iterable[Trade], initial_cash: float) -> list[float]:
    curve = [float(initial_cash)]
    equity = float(initial_cash)
    for trade in trades:
        equity += trade.pnl
        curve.append(equity)
    return curve


def summarize(
    trades: Sequence[Trade],
    initial_cash: float = 1_000_000.0,
    equity_curve: Sequence[float] | None = None,
) -> Metrics:
    """Aggregate a list of closed trades into a :class:`Metrics` snapshot."""

    if not trades:
        return Metrics()

    wins = [t for t in trades if t.pnl > 0]
    losses = [t for t in trades if t.pnl <= 0]
    gross_profit = sum(t.pnl for t in wins)
    gross_loss = abs(sum(t.pnl for t in losses))
    net = sum(t.pnl for t in trades)

    curve = list(equity_curve) if equity_curve is not None else equity_curve_from_trades(trades, initial_cash)
    dd_abs, dd_pct = max_drawdown(curve)

    avg_win = gross_profit / len(wins) if wins else 0.0
    avg_loss = gross_loss / len(losses) if losses else 0.0

    return Metrics(
        trades=len(trades),
        wins=len(wins),
        losses=len(losses),
        win_rate=len(wins) / len(trades) * 100.0,
        gross_profit=gross_profit,
        gross_loss=gross_loss,
        net_pnl=net,
        profit_factor=_profit_factor(gross_profit, gross_loss),
        expectancy=net / len(trades),
        expectancy_pct=sum(t.return_pct for t in trades) / len(trades),
        avg_win=avg_win,
        avg_loss=avg_loss,
        payoff_ratio=(avg_win / avg_loss) if avg_loss > 0 else math.inf if avg_win > 0 else 0.0,
        total_return_pct=net / initial_cash * 100.0,
        max_drawdown=dd_abs,
        max_drawdown_pct=dd_pct,
        fees_paid=sum(t.fee for t in trades),
        best_trade=max(t.pnl for t in trades),
        worst_trade=min(t.pnl for t in trades),
    )


def format_metrics(metrics: Metrics, title: str = "Performance") -> str:
    """Render metrics as a compact, CLI-friendly block."""

    def money(value: float) -> str:
        return f"{value:,.0f}"

    def ratio(value: float) -> str:
        return "inf" if math.isinf(value) else f"{value:.2f}"

    lines = [
        f"{title}",
        f"  trades          : {metrics.trades}  (win {metrics.wins} / loss {metrics.losses})",
        f"  win rate        : {metrics.win_rate:.1f}%",
        f"  net PnL         : {money(metrics.net_pnl)} KRW  ({metrics.total_return_pct:+.2f}%)",
        f"  profit factor   : {ratio(metrics.profit_factor)}",
        f"  expectancy      : {money(metrics.expectancy)} KRW/trade  ({metrics.expectancy_pct:+.3f}%)",
        f"  payoff ratio    : {ratio(metrics.payoff_ratio)}  (avg win {money(metrics.avg_win)} / avg loss {money(metrics.avg_loss)})",
        f"  max drawdown    : {money(metrics.max_drawdown)} KRW  ({metrics.max_drawdown_pct:.2f}%)",
        f"  fees paid       : {money(metrics.fees_paid)} KRW",
    ]
    return "\n".join(lines)
