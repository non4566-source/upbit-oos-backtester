from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from upbit_oos.models import Candle, Regime
from upbit_oos.regime import align_regimes, classify_candles, ema, regime_map

BASE = datetime(2025, 1, 1, tzinfo=timezone.utc)


def series(closes: list[float], step_minutes: int = 60) -> list[Candle]:
    candles = []
    for i, close in enumerate(closes):
        prev = closes[i - 1] if i else close
        candles.append(
            Candle(
                timestamp=BASE + timedelta(minutes=step_minutes * i),
                open=prev,
                high=max(prev, close) * 1.001,
                low=min(prev, close) * 0.999,
                close=close,
                volume=1.0,
            )
        )
    return candles


def test_ema_warmup_and_constant_series():
    values = [10.0] * 10
    result = ema(values, 4)
    assert result[:3] == [None, None, None]
    assert result[3] == pytest.approx(10.0)
    assert all(value == pytest.approx(10.0) for value in result[3:])


def test_ema_matches_manual_recursion():
    values = [1, 2, 3, 4, 5]
    result = ema(values, 3)
    # seed = (1 + 2 + 3) / 3 = 2, multiplier = 0.5
    assert result[2] == pytest.approx(2.0)
    assert result[3] == pytest.approx(3.0)   # 2 + 0.5 * (4 - 2)
    assert result[4] == pytest.approx(4.0)   # 3 + 0.5 * (5 - 3)


def test_ema_short_series_is_all_none():
    assert ema([1.0, 2.0], 5) == [None, None]


def test_ema_rejects_bad_period():
    with pytest.raises(ValueError):
        ema([1.0], 0)


def test_uptrend_is_bull_after_warmup():
    candles = series([100 + i for i in range(80)])
    regimes = classify_candles(candles, fast_period=10, slow_period=30)
    assert regimes[10] is Regime.UNKNOWN
    assert regimes[-1] is Regime.BULL


def test_downtrend_is_bear():
    candles = series([200 - i for i in range(80)])
    regimes = classify_candles(candles, fast_period=10, slow_period=30)
    assert regimes[-1] is Regime.BEAR


def test_regime_map_keys_follow_candles():
    candles = series([100 + (i % 5) for i in range(40)])
    mapping = regime_map(candles, fast_period=5, slow_period=10)
    assert list(mapping) == [c.timestamp for c in candles]


def test_classify_rejects_inverted_periods():
    with pytest.raises(ValueError):
        classify_candles(series([1.0, 2.0, 3.0]), fast_period=10, slow_period=10)


def test_align_regimes_forward_fills_without_lookahead():
    t0 = BASE
    t1 = BASE + timedelta(minutes=5)
    t2 = BASE + timedelta(minutes=10)
    t3 = BASE + timedelta(minutes=15)
    reference = {t0: Regime.BULL, t2: Regime.BEAR}
    aligned = align_regimes([t0, t1, t2, t3], reference)
    assert aligned == {t0: Regime.BULL, t1: Regime.BULL, t2: Regime.BEAR, t3: Regime.BEAR}


def test_align_regimes_before_first_reference_is_unknown():
    t0 = BASE
    t1 = BASE + timedelta(minutes=5)
    aligned = align_regimes([t0], {t1: Regime.BULL})
    assert aligned[t0] is Regime.UNKNOWN
