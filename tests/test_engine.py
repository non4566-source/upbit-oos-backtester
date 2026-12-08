from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from upbit_oos.engine import Backtester, BreakoutStrategy
from upbit_oos.models import BacktestConfig, Candle, Regime
from upbit_oos.synthetic import generate_demo_data

BASE = datetime(2025, 1, 1, tzinfo=timezone.utc)


def candle(index: int, o: float, h: float, l: float, c: float, v: float = 100.0) -> Candle:
    return Candle(BASE + timedelta(minutes=5 * index), o, h, l, c, v)


def flat_series(count: int = 10, price: float = 100.0) -> list[Candle]:
    return [candle(i, price, price * 1.001, price * 0.999, price) for i in range(count)]


def entry_once(index: int, candles) -> bool:
    return index == 0


FREE = dict(fee_rate=0.0, slippage_bps=0.0)


def test_entry_is_filled_at_next_open_with_slippage():
    candles = [candle(0, 100, 100.5, 99.5, 100), candle(1, 101, 101.5, 100.5, 101.2), candle(2, 101.2, 101.6, 101.0, 101.4)]
    config = BacktestConfig(fee_rate=0.0, slippage_bps=10.0, stop_loss_pct=0.05, take_profit_pct=0.10, max_hold_bars=10)
    result = Backtester(config).run(candles, entry_once)
    assert len(result.trades) == 1
    assert result.trades[0].entry_price == pytest.approx(101 * 1.001)
    assert result.trades[0].exit_reason == "end_of_data"


def test_stop_loss_exit_price_and_loss_size():
    candles = [
        candle(0, 100, 100.4, 99.6, 100),
        candle(1, 100, 100.4, 98.0, 99.0),  # hits the 1% stop at 99
        candle(2, 99.0, 99.2, 98.8, 99.0),
    ]
    config = BacktestConfig(risk_per_trade=0.005, max_position_pct=0.9, stop_loss_pct=0.01, take_profit_pct=0.05, max_hold_bars=50, **FREE)
    result = Backtester(config).run(candles, entry_once)
    trade = result.trades[0]
    assert trade.exit_reason == "stop_loss"
    assert trade.exit_price == pytest.approx(99.0)
    # 0.5% of 1,000,000 = 5,000 KRW risked to the stop
    assert trade.pnl == pytest.approx(-5_000.0, rel=1e-6)


def test_take_profit_exit():
    candles = [
        candle(0, 100, 100.4, 99.6, 100),
        candle(1, 100, 103.0, 99.9, 102.5),  # target at 102
        candle(2, 102.5, 102.8, 102.0, 102.2),
    ]
    config = BacktestConfig(stop_loss_pct=0.01, take_profit_pct=0.02, max_hold_bars=50, **FREE)
    trade = Backtester(config).run(candles, entry_once).trades[0]
    assert trade.exit_reason == "take_profit"
    assert trade.exit_price == pytest.approx(102.0)
    assert trade.return_pct == pytest.approx(2.0, rel=1e-6)


def test_stop_wins_when_both_levels_are_touched_in_one_candle():
    candles = [
        candle(0, 100, 100.4, 99.6, 100),
        candle(1, 100, 105.0, 97.0, 103.0),  # both stop (99) and target (102) touched
        candle(2, 103, 103.5, 102.5, 103.2),
    ]
    config = BacktestConfig(stop_loss_pct=0.01, take_profit_pct=0.02, max_hold_bars=50, **FREE)
    trade = Backtester(config).run(candles, entry_once).trades[0]
    assert trade.exit_reason == "stop_loss"


def test_gap_through_stop_fills_at_open():
    candles = [
        candle(0, 100, 100.4, 99.6, 100),
        candle(1, 100, 100.2, 99.2, 99.8),
        candle(2, 95.0, 95.5, 94.0, 94.5),  # gap far below the stop
        candle(3, 94.5, 95.0, 94.0, 94.8),
    ]
    config = BacktestConfig(stop_loss_pct=0.01, take_profit_pct=0.05, max_hold_bars=50, **FREE)
    trade = Backtester(config).run(candles, entry_once).trades[0]
    assert trade.exit_reason == "stop_loss"
    assert trade.exit_price == pytest.approx(95.0)


def test_time_stop_exits_on_close_after_hold_limit():
    candles = flat_series(8)
    config = BacktestConfig(stop_loss_pct=0.05, take_profit_pct=0.05, max_hold_bars=2, **FREE)
    trade = Backtester(config).run(candles, entry_once).trades[0]
    assert trade.exit_reason == "time_stop"
    assert trade.bars_held == 2


def test_regime_filter_blocks_bear_entries():
    candles = flat_series(12)
    regimes = {c.timestamp: Regime.BEAR for c in candles}
    config = BacktestConfig(allowed_regimes=(Regime.BULL,), **FREE)
    assert Backtester(config).run(candles, entry_once, regimes).trades == []

    allowed_bear = BacktestConfig(allowed_regimes=(Regime.BEAR,), **FREE)
    result = Backtester(allowed_bear).run(candles, entry_once, regimes)
    assert len(result.trades) == 1
    assert result.trades[0].regime is Regime.BEAR


def test_regime_is_read_on_the_fill_bar_not_the_signal_bar():
    candles = flat_series(12)
    regimes = {c.timestamp: Regime.BEAR for c in candles}
    regimes[candles[1].timestamp] = Regime.BULL
    config = BacktestConfig(allowed_regimes=(Regime.BULL,), **FREE)
    result = Backtester(config).run(candles, entry_once, regimes)
    assert len(result.trades) == 1


def test_position_cap_limits_notional():
    candles = [
        candle(0, 100, 100.4, 99.6, 100),
        candle(1, 100, 100.4, 99.6, 100),
        candle(2, 100, 100.4, 99.6, 100),
    ]
    config = BacktestConfig(risk_per_trade=0.005, max_position_pct=0.5, stop_loss_pct=0.001, take_profit_pct=0.5, max_hold_bars=10, **FREE)
    trade = Backtester(config).run(candles, entry_once).trades[0]
    assert trade.quantity * trade.entry_price == pytest.approx(500_000.0, rel=1e-9)


def test_fees_and_slippage_reduce_pnl():
    candles = [
        candle(0, 100, 100.4, 99.6, 100),
        candle(1, 100, 102.5, 99.9, 102.2),
        candle(2, 102.2, 102.6, 102.0, 102.3),
    ]
    free = Backtester(BacktestConfig(stop_loss_pct=0.01, take_profit_pct=0.02, max_hold_bars=10, **FREE)).run(candles, entry_once)
    paid = Backtester(
        BacktestConfig(fee_rate=0.0005, slippage_bps=5.0, stop_loss_pct=0.01, take_profit_pct=0.02, max_hold_bars=10)
    ).run(candles, entry_once)
    assert paid.trades[0].pnl < free.trades[0].pnl
    assert paid.trades[0].fee > 0


def test_min_notional_blocks_tiny_orders():
    candles = flat_series(6)
    config = BacktestConfig(initial_cash=4_000, min_notional=5_000, **FREE)
    assert Backtester(config).run(candles, entry_once).trades == []


def test_equity_curve_and_final_equity_are_consistent():
    candles = [
        candle(0, 100, 100.4, 99.6, 100),
        candle(1, 100, 103.0, 99.9, 102.5),
        candle(2, 102.5, 102.8, 102.0, 102.2),
    ]
    config = BacktestConfig(stop_loss_pct=0.01, take_profit_pct=0.02, max_hold_bars=10, **FREE)
    result = Backtester(config).run(candles, entry_once)
    assert result.final_equity == pytest.approx(result.equity_curve[-1][1])
    assert result.final_equity == pytest.approx(config.initial_cash + sum(t.pnl for t in result.trades))


def test_breakout_strategy_requires_volume_and_new_high():
    candles = [candle(i, 100, 100.5, 99.5, 100, 100) for i in range(5)]
    strategy = BreakoutStrategy(lookback=3, volume_multiplier=1.5)
    assert strategy(4, candles) is False
    spike = candles[:4] + [candle(4, 100, 101.5, 99.9, 101.0, 400)]
    assert strategy(4, spike) is True


def test_demo_data_is_deterministic_and_valid():
    pair_a, btc_a = generate_demo_data(days=12, seed=3)
    pair_b, btc_b = generate_demo_data(days=12, seed=3)
    assert [c.close for c in pair_a] == [c.close for c in pair_b]
    assert [c.close for c in btc_a] == [c.close for c in btc_b]
    assert len(pair_a) == 12 * 288
    assert len(btc_a) == 12 * 24
    for c in pair_a[:50]:
        assert c.low <= min(c.open, c.close) <= max(c.open, c.close) <= c.high


def test_demo_run_produces_trades_and_reports():
    pair, btc = generate_demo_data(days=40, seed=7)
    from upbit_oos.regime import classify_candles

    regimes = {c.timestamp: r for c, r in zip(btc, classify_candles(btc))}
    config = BacktestConfig(fee_rate=0.0005, slippage_bps=5.0)
    result = Backtester(config).run(pair, BreakoutStrategy(), regimes)
    assert result.trades, "demo should generate at least one trade"
    assert all(t.regime is Regime.BULL for t in result.trades)
    assert "Backtest summary" in result.report()
    assert "By regime" in result.report()


def test_backtester_requires_two_candles():
    with pytest.raises(ValueError):
        Backtester().run([candle(0, 100, 101, 99, 100)], entry_once)


def test_missing_regime_series_labels_trades_unknown():
    candles = flat_series(6)
    trade = Backtester(BacktestConfig(**FREE)).run(candles, entry_once).trades[0]
    assert trade.regime is Regime.UNKNOWN
    assert trade.notional == pytest.approx(trade.entry_price * trade.quantity)
