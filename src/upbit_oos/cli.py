"""Command line interface.

``python -m upbit_oos.cli --demo`` runs a full, offline example: synthetic
5-minute candles, a BTC 1-hour regime series, cost-aware execution and an
unfiltered comparison.

``python -m upbit_oos.cli --csv candles.csv --btc-csv btc_1h.csv`` runs your
own data (CSV columns: timestamp, open, high, low, close, volume).
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence

from . import __version__
from .engine import Backtester, BreakoutStrategy
from .metrics import Metrics
from .models import BacktestConfig, Candle, Regime
from .regime import classify_candles
from .synthetic import generate_demo_data

GATES = {"min_trades": 30, "min_profit_factor": 1.2, "min_expectancy": 0.0}


def _parse_timestamp(value: str) -> datetime:
    value = value.strip()
    if value.isdigit():
        number = int(value)
        if number > 10_000_000_000:  # milliseconds
            number //= 1000
        return datetime.fromtimestamp(number, tz=timezone.utc)
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def load_csv(path: str) -> list[Candle]:
    """Load OHLCV candles from a CSV file with a header row."""

    candles: list[Candle] = []
    with open(path, newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise ValueError(f"{path}: missing header row")
        columns = {name.strip().lower(): name for name in reader.fieldnames}
        required = ["open", "high", "low", "close"]
        missing = [name for name in required if name not in columns]
        if missing:
            raise ValueError(f"{path}: missing columns {missing}")
        time_key = next(
            (columns[key] for key in ("timestamp", "time", "datetime", "date") if key in columns),
            None,
        )
        if time_key is None:
            raise ValueError(f"{path}: missing timestamp column")
        for row in reader:
            candles.append(
                Candle(
                    timestamp=_parse_timestamp(row[time_key]),
                    open=float(row[columns["open"]]),
                    high=float(row[columns["high"]]),
                    low=float(row[columns["low"]]),
                    close=float(row[columns["close"]]),
                    volume=float(row[columns["volume"]]) if "volume" in columns else 0.0,
                )
            )
    candles.sort(key=lambda c: c.timestamp)
    return candles


def _money(value: float) -> str:
    return f"{value:,.0f}"


def _ratio(value: float) -> str:
    return "inf" if math.isinf(value) else f"{value:.2f}"


def gate_report(metrics: Metrics) -> list[tuple[str, bool, str]]:
    return [
        ("trades >= 30", metrics.trades >= GATES["min_trades"], f"{metrics.trades}"),
        ("profit factor >= 1.2", metrics.profit_factor >= GATES["min_profit_factor"], _ratio(metrics.profit_factor)),
        ("expectancy > 0", metrics.expectancy > GATES["min_expectancy"], _money(metrics.expectancy) + " KRW"),
    ]


def _print_gates(metrics: Metrics) -> None:
    print("Acceptance gates (simulation -> paper-trading)")
    for name, passed, actual in gate_report(metrics):
        print(f"  [{'PASS' if passed else 'FAIL'}] {name:<22} actual: {actual}")


def _result_payload(result) -> dict:
    def metrics_dict(m: Metrics) -> dict:
        data = m.as_dict()
        return {k: (None if isinstance(v, float) and math.isinf(v) else v) for k, v in data.items()}

    cfg = result.config
    return {
        "version": __version__,
        "config": {
            "initial_cash": cfg.initial_cash,
            "fee_rate": cfg.fee_rate,
            "slippage_bps": cfg.slippage_bps,
            "round_trip_cost_pct": cfg.round_trip_cost_pct,
            "risk_per_trade": cfg.risk_per_trade,
            "max_position_pct": cfg.max_position_pct,
            "stop_loss_pct": cfg.stop_loss_pct,
            "take_profit_pct": cfg.take_profit_pct,
            "max_hold_bars": cfg.max_hold_bars,
            "allowed_regimes": [r.value for r in cfg.allowed_regimes],
        },
        "metrics": metrics_dict(result.metrics),
        "by_regime": {regime.value: metrics_dict(m) for regime, m in result.by_regime.items()},
        "gates": {name: passed for name, passed, _ in gate_report(result.metrics)},
        "final_equity": result.final_equity,
        "trades": [
            {
                "entry_time": t.entry_time.isoformat(),
                "exit_time": t.exit_time.isoformat(),
                "entry_price": t.entry_price,
                "exit_price": t.exit_price,
                "quantity": t.quantity,
                "fee": t.fee,
                "pnl": t.pnl,
                "return_pct": t.return_pct,
                "bars_held": t.bars_held,
                "exit_reason": t.exit_reason,
                "regime": t.regime.value,
            }
            for t in result.trades
        ],
    }


def _write_outputs(result, json_path: str | None, trades_path: str | None) -> None:
    if json_path:
        Path(json_path).write_text(json.dumps(_result_payload(result), indent=2), encoding="utf-8")
        print(f"\nJSON report written to {json_path}")
    if trades_path:
        fields = [
            "entry_time",
            "exit_time",
            "entry_price",
            "exit_price",
            "quantity",
            "fee",
            "pnl",
            "return_pct",
            "bars_held",
            "exit_reason",
            "regime",
        ]
        with open(trades_path, "w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            for t in result.trades:
                writer.writerow(
                    {
                        "entry_time": t.entry_time.isoformat(),
                        "exit_time": t.exit_time.isoformat(),
                        "entry_price": f"{t.entry_price:.8f}",
                        "exit_price": f"{t.exit_price:.8f}",
                        "quantity": f"{t.quantity:.8f}",
                        "fee": f"{t.fee:.2f}",
                        "pnl": f"{t.pnl:.2f}",
                        "return_pct": f"{t.return_pct:.4f}",
                        "bars_held": t.bars_held,
                        "exit_reason": t.exit_reason,
                        "regime": t.regime.value,
                    }
                )
        print(f"Trade list written to {trades_path}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="upbit-oos",
        description="Cost-aware OOS backtester for Upbit KRW spot strategies.",
    )
    parser.add_argument("--version", action="version", version=f"upbit-oos {__version__}")
    source = parser.add_argument_group("data")
    source.add_argument("--demo", action="store_true", help="run the offline synthetic demo")
    source.add_argument("--csv", help="OHLCV CSV for the traded pair")
    source.add_argument("--btc-csv", help="OHLCV CSV for BTC regime reference (usually 1h)")
    source.add_argument("--days", type=int, default=120, help="demo length in days (default: 120)")
    source.add_argument("--seed", type=int, default=7, help="demo RNG seed (default: 7)")

    model = parser.add_argument_group("costs and risk")
    model.add_argument("--cash", type=float, default=1_000_000.0, help="initial cash in KRW")
    model.add_argument("--fee", type=float, default=0.0005, help="fee per side, e.g. 0.0005")
    model.add_argument("--slippage-bps", type=float, default=5.0, help="slippage per side in bps")
    model.add_argument("--risk-pct", type=float, default=0.5, help="percent of equity risked per trade")
    model.add_argument("--max-position-pct", type=float, default=50.0, help="max notional as percent of equity")
    model.add_argument("--stop-pct", type=float, default=1.0, help="stop distance in percent")
    model.add_argument("--tp-pct", type=float, default=2.0, help="take-profit distance in percent")
    model.add_argument("--max-hold", type=int, default=60, help="time stop in bars")
    model.add_argument("--no-regime-filter", action="store_true", help="allow entries in every regime")

    strategy = parser.add_argument_group("strategy")
    strategy.add_argument("--lookback", type=int, default=20, help="breakout lookback bars")
    strategy.add_argument("--volume-mult", type=float, default=1.5, help="volume confirmation multiple")

    out = parser.add_argument_group("output")
    out.add_argument("--json", dest="json_path", help="write a JSON report here")
    out.add_argument("--trades-csv", dest="trades_path", help="write the trade list as CSV here")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if not args.demo and not args.csv:
        parser.print_help()
        return 0

    config = BacktestConfig(
        initial_cash=args.cash,
        fee_rate=args.fee,
        slippage_bps=args.slippage_bps,
        risk_per_trade=args.risk_pct / 100.0,
        max_position_pct=args.max_position_pct / 100.0,
        stop_loss_pct=args.stop_pct / 100.0,
        take_profit_pct=args.tp_pct / 100.0,
        max_hold_bars=args.max_hold,
        allowed_regimes=(Regime.BULL,) if not args.no_regime_filter else (Regime.BULL, Regime.BEAR, Regime.UNKNOWN),
    )
    strategy = BreakoutStrategy(lookback=args.lookback, volume_multiplier=args.volume_mult)

    if args.demo:
        pair, btc = generate_demo_data(days=args.days, seed=args.seed)
        regime_series = {c.timestamp: r for c, r in zip(btc, classify_candles(btc))}
        print(f"upbit-oos-backtester {__version__}")
        print(
            f"data: synthetic, {args.days} days, {len(pair):,} x 5m candles, "
            f"{len(btc):,} x 1h BTC candles (seed {args.seed})"
        )
        print("note: synthetic prices are not market data; results only exercise the engine.\n")

        filtered = Backtester(config).run(pair, strategy, regime_series)
        print(filtered.report())
        print()
        _print_gates(filtered.metrics)

        unfiltered_cfg = BacktestConfig(
            initial_cash=config.initial_cash,
            fee_rate=config.fee_rate,
            slippage_bps=config.slippage_bps,
            risk_per_trade=config.risk_per_trade,
            max_position_pct=config.max_position_pct,
            stop_loss_pct=config.stop_loss_pct,
            take_profit_pct=config.take_profit_pct,
            max_hold_bars=config.max_hold_bars,
            min_notional=config.min_notional,
            allowed_regimes=(Regime.BULL, Regime.BEAR, Regime.UNKNOWN),
        )
        unfiltered = Backtester(unfiltered_cfg).run(pair, strategy, regime_series)
        print("\nComparison: same data, regime filter OFF")
        print(unfiltered.report())
        if Regime.BEAR in unfiltered.by_regime:
            bear = unfiltered.by_regime[Regime.BEAR]
            print(
                f"\n  BEAR entries alone: {bear.trades} trades, net {_money(bear.net_pnl)} KRW, "
                f"PF {_ratio(bear.profit_factor)} - this is what the filter removes."
            )
        _write_outputs(filtered, args.json_path, args.trades_path)
        return 0

    pair = load_csv(args.csv)
    btc = load_csv(args.btc_csv) if args.btc_csv else None
    regime_series = {c.timestamp: r for c, r in zip(btc, classify_candles(btc))} if btc else None
    if regime_series is None:
        print("warning: no --btc-csv given, regime filter is inactive\n", file=sys.stderr)

    result = Backtester(config).run(pair, strategy, regime_series)
    print(f"upbit-oos-backtester {__version__}")
    print(f"data: {args.csv} ({len(pair):,} candles)\n")
    print(result.report())
    print()
    _print_gates(result.metrics)
    _write_outputs(result, args.json_path, args.trades_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
