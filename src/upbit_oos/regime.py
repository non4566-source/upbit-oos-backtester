"""BTC trend-regime filter.

A very large share of spot-strategy losses comes from taking long entries
while the whole market is in a downtrend. This module labels every bar as
``BULL`` or ``BEAR`` with a slow EMA pair, so results can be reported per
regime and entries can be blocked in ``BEAR``.
"""

from __future__ import annotations

from bisect import bisect_right
from datetime import datetime
from typing import Iterable, Sequence

from .models import Candle, Regime


def ema(values: Sequence[float], period: int) -> list[float | None]:
    """Exponential moving average seeded with an SMA.

    Returns one entry per input value; the first ``period - 1`` entries are
    ``None`` because the EMA is not defined yet.
    """

    if period < 1:
        raise ValueError("period must be >= 1")
    out: list[float | None] = [None] * len(values)
    if len(values) < period:
        return out
    seed = sum(values[:period]) / period
    multiplier = 2.0 / (period + 1)
    out[period - 1] = seed
    prev = seed
    for i in range(period, len(values)):
        prev = (values[i] - prev) * multiplier + prev
        out[i] = prev
    return out


def classify_candles(
    candles: Sequence[Candle],
    fast_period: int = 20,
    slow_period: int = 50,
) -> list[Regime]:
    """Label each candle's *close* with the regime known at that moment.

    ``BULL`` requires the fast EMA above the slow EMA **and** price above the
    slow EMA. Anything else (including warm-up bars) is ``BEAR``/``UNKNOWN``.
    """

    if fast_period >= slow_period:
        raise ValueError("fast_period must be shorter than slow_period")
    closes = [c.close for c in candles]
    fast = ema(closes, fast_period)
    slow = ema(closes, slow_period)
    regimes: list[Regime] = []
    for close, f, s in zip(closes, fast, slow):
        if f is None or s is None:
            regimes.append(Regime.UNKNOWN)
        elif f > s and close > s:
            regimes.append(Regime.BULL)
        else:
            regimes.append(Regime.BEAR)
    return regimes


def regime_map(
    btc_candles: Sequence[Candle],
    fast_period: int = 20,
    slow_period: int = 50,
) -> dict[datetime, Regime]:
    """Mapping of candle timestamp -> regime for the BTC reference series."""

    return {c.timestamp: r for c, r in zip(btc_candles, classify_candles(btc_candles, fast_period, slow_period))}


def align_regimes(
    timestamps: Iterable[datetime],
    reference: dict[datetime, Regime] | Sequence[tuple[datetime, Regime]],
) -> dict[datetime, Regime]:
    """Forward-fill the last known regime onto arbitrary timestamps.

    This lets a 5-minute strategy use a 1-hour regime series without looking
    ahead: the regime applied to a timestamp is the most recent reference
    value at or before it.
    """

    items = sorted(reference.items() if isinstance(reference, dict) else reference)
    if not items:
        return {ts: Regime.UNKNOWN for ts in timestamps}

    keys = [ts for ts, _ in items]
    values = [r for _, r in items]
    aligned: dict[datetime, Regime] = {}
    for ts in timestamps:
        idx = bisect_right(keys, ts) - 1
        aligned[ts] = values[idx] if idx >= 0 else Regime.UNKNOWN
    return aligned
