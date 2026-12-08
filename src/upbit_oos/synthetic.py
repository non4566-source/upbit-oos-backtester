"""Deterministic synthetic market data for the ``--demo`` mode.

No API keys, no network, no private data: just a seeded random walk with
alternating trend phases so you can see how costs and the BTC regime filter
change the outcome.
"""

from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone

from .models import Candle

# Daily drift (fraction) per phase, in days: long bull, sharp bear, chop,
# recovery, second bear. Chosen to make regime behaviour obvious.
_PHASES: tuple[tuple[int, float], ...] = (
    (28, 0.035),
    (22, -0.030),
    (12, 0.000),
    (28, 0.028),
    (30, -0.022),
)


def _drift_by_day(days: int) -> list[float]:
    drift: list[float] = []
    for length, rate in _PHASES:
        drift.extend([rate] * length)
    if len(drift) < days:
        drift.extend([0.0] * (days - len(drift)))
    return drift[:days]


def _walk(
    total_bars: int,
    bars_per_day: int,
    drift_by_day: list[float],
    sigma: float,
    start_price: float,
    start: datetime,
    step: timedelta,
    rng: random.Random,
) -> list[Candle]:
    candles: list[Candle] = []
    price = start_price
    for i in range(total_bars):
        day = min(i // bars_per_day, len(drift_by_day) - 1)
        drift = drift_by_day[day] / bars_per_day
        open_price = price
        close = max(1.0, open_price * (1.0 + drift + rng.gauss(0.0, sigma)))
        body = abs(close - open_price) / open_price
        wick = sigma * (0.3 + abs(rng.gauss(0.6, 0.5)))
        high = max(open_price, close) * (1.0 + wick)
        low = min(open_price, close) * (1.0 - wick)
        volume = 1_000.0 * rng.lognormvariate(0.0, 0.45) * (1.0 + 12.0 * body)
        candles.append(
            Candle(
                timestamp=start + step * i,
                open=round(open_price, 4),
                high=round(high, 4),
                low=round(max(low, 0.01), 4),
                close=round(close, 4),
                volume=round(volume, 2),
            )
        )
        price = close
    return candles


def generate_demo_data(
    days: int = 120,
    interval_minutes: int = 5,
    seed: int = 7,
    pair_start: float = 1_200.0,
    btc_start: float = 50_000_000.0,
) -> tuple[list[Candle], list[Candle]]:
    """Return ``(pair_candles, btc_1h_candles)`` for a synthetic market.

    The pair trades on ``interval_minutes`` while the BTC reference series is
    hourly, mirroring a realistic setup (5m entries, 1h regime filter).
    """

    if days < 10:
        raise ValueError("demo needs at least 10 days")
    bars_per_day = 24 * 60 // interval_minutes
    total = days * bars_per_day
    start = datetime(2025, 1, 1, tzinfo=timezone.utc)
    drift = _drift_by_day(days)

    pair_rng = random.Random(seed)
    btc_rng = random.Random(seed + 1)

    pair = _walk(
        total,
        bars_per_day,
        drift,
        sigma=0.0042,
        start_price=pair_start,
        start=start,
        step=timedelta(minutes=interval_minutes),
        rng=pair_rng,
    )
    btc = _walk(
        days * 24,
        24,
        drift,
        sigma=0.0075,
        start_price=btc_start,
        start=start,
        step=timedelta(hours=1),
        rng=btc_rng,
    )
    return pair, btc
