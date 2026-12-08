from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

import pytest

from upbit_oos.metrics import equity_curve_from_trades, max_drawdown, summarize
from upbit_oos.models import Regime, Trade

BASE = datetime(2025, 1, 1, tzinfo=timezone.utc)


def trade(pnl: float, ret: float | None = None, fee: float = 0.0, bars: int = 1) -> Trade:
    entry = 100.0
    exit_price = entry + pnl / 10.0
    return Trade(
        entry_time=BASE,
        exit_time=BASE + timedelta(minutes=5 * bars),
        entry_price=entry,
        exit_price=exit_price,
        quantity=10.0,
        fee=fee,
        pnl=pnl,
        return_pct=ret if ret is not None else pnl / 1000.0 * 100.0,
        bars_held=bars,
        exit_reason="time_stop",
        regime=Regime.BULL,
    )


def test_empty_trade_list_is_all_zero():
    metrics = summarize([])
    assert metrics.trades == 0
    assert metrics.net_pnl == 0
    assert metrics.profit_factor == 0
    assert metrics.max_drawdown_pct == 0


def test_profit_factor_win_rate_and_expectancy():
    trades = [trade(300), trade(200), trade(-100), trade(-100)]
    metrics = summarize(trades, initial_cash=10_000)
    assert metrics.trades == 4
    assert metrics.wins == 2
    assert metrics.losses == 2
    assert metrics.win_rate == pytest.approx(50.0)
    assert metrics.gross_profit == pytest.approx(500)
    assert metrics.gross_loss == pytest.approx(200)
    assert metrics.profit_factor == pytest.approx(2.5)
    assert metrics.net_pnl == pytest.approx(300)
    assert metrics.expectancy == pytest.approx(75)
    assert metrics.avg_win == pytest.approx(250)
    assert metrics.avg_loss == pytest.approx(100)
    assert metrics.payoff_ratio == pytest.approx(2.5)
    assert metrics.total_return_pct == pytest.approx(3.0)


def test_profit_factor_is_infinite_without_losses():
    metrics = summarize([trade(100), trade(50)], initial_cash=1_000)
    assert math.isinf(metrics.profit_factor)
    assert math.isinf(metrics.payoff_ratio)


def test_max_drawdown_absolute_and_percent():
    drop, pct = max_drawdown([100.0, 120.0, 90.0, 130.0, 125.0])
    assert drop == pytest.approx(30.0)
    assert pct == pytest.approx(25.0)


def test_max_drawdown_empty_curve():
    assert max_drawdown([]) == (0.0, 0.0)


def test_equity_curve_starts_with_initial_cash_and_accumulates_pnl():
    trades = [trade(10), trade(-4), trade(2)]
    curve = equity_curve_from_trades(trades, 1_000.0)
    assert curve == pytest.approx([1_000.0, 1_010.0, 1_006.0, 1_008.0])
    metrics = summarize(trades, initial_cash=1_000.0)
    assert metrics.net_pnl == pytest.approx(8.0)
    assert metrics.max_drawdown == pytest.approx(4.0)


def test_fees_are_summed():
    metrics = summarize([trade(10, fee=1.5), trade(20, fee=2.5)])
    assert metrics.fees_paid == pytest.approx(4.0)
