# upbit-oos-backtester

[![CI](https://github.com/non4566-source/upbit-oos-backtester/actions/workflows/ci.yml/badge.svg)](https://github.com/non4566-source/upbit-oos-backtester/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

A small, dependency-free backtester for **Upbit KRW spot** strategies that puts
the two things hobby trading bots usually skip first:

1. **Real costs** — 0.05% fee per side plus configurable slippage (0.20% round
   trip by default).
2. **A BTC regime gate and per-regime reporting** — long entries are blocked
   while BTC is below its slow EMA, and results are split into `BULL` / `BEAR`
   so a strategy that only works in an uptrend cannot hide behind a blended
   equity curve.

Signals are evaluated on a **closed** candle and filled at the **next** open, so
there is no look-ahead. Stops are checked before targets inside the same candle,
which keeps results on the pessimistic side.

> This is a research and validation tool, not a trading bot and not financial
> advice. Synthetic demo prices are manufactured; they are not market data.

---

## Install

```bash
git clone https://github.com/non4566-source/upbit-oos-backtester.git
cd upbit-oos-backtester
python -m pip install -e ".[dev]"     # dev extra adds pytest
```

Python 3.10 or newer. No runtime dependencies.

## Quick start (no API keys, no network)

```bash
python -m upbit_oos.cli --demo
```

The demo builds 120 days of synthetic 5-minute candles plus a synthetic hourly
BTC series, runs a Donchian breakout strategy twice — once with the regime
filter, once without — and prints metrics for both:

```
Acceptance gates (simulation -> paper-trading)
  [PASS] trades >= 30           actual: 115
  [FAIL] profit factor >= 1.2   actual: 0.89
  [FAIL] expectancy > 0         actual: -418 KRW

Comparison: same data, regime filter OFF
...
  BEAR entries alone: 80 trades, net -104,500 KRW, PF 0.64 - this is what the filter removes.
```

That is the point of the tool: the same strategy looks merely "meh" with the
gate and clearly broken without it. A demo that fails the gates is the expected,
honest outcome of a random-walk strategy — treat the gates as a filter, not a
scoreboard.

## Run your own candles

```bash
python -m upbit_oos.cli \
  --csv krw-btc_5m.csv \
  --btc-csv krw-btc_1h.csv \
  --fee 0.0005 --slippage-bps 5 \
  --stop-pct 1.0 --tp-pct 2.0 --max-hold 60 \
  --json out/report.json --trades-csv out/trades.csv
```

CSV needs a header row with `timestamp, open, high, low, close` and optionally
`volume`. Timestamps may be ISO-8601 or epoch seconds/milliseconds. The
`--btc-csv` file is the reference series for the regime filter; without it the
filter is disabled and a warning is printed.

Collecting candles with [`pyupbit`](https://github.com/sharebook-kr/pyupbit):

```python
import csv, pyupbit

def dump(ticker: str, interval: str, count: int, path: str) -> None:
    df = pyupbit.get_ohlcv(ticker, interval=interval, count=count)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["timestamp", "open", "high", "low", "close", "volume"])
        for ts, row in df.iterrows():
            w.writerow([ts.isoformat(), row["open"], row["high"], row["low"], row["close"], row["volume"]])

dump("KRW-BTC", "minute5", 20000, "krw-btc_5m.csv")
dump("KRW-BTC", "minute60", 5000, "krw-btc_1h.csv")
```

## Use it as a library

```python
from upbit_oos import Backtester, BacktestConfig, BreakoutStrategy, Regime, classify_candles

pair = [...]        # list[Candle] for the traded market
btc = [...]         # list[Candle], hourly, for the regime filter
regimes = {c.timestamp: r for c, r in zip(btc, classify_candles(btc, fast_period=20, slow_period=50))}

config = BacktestConfig(
    initial_cash=1_000_000,
    fee_rate=0.0005,
    slippage_bps=5.0,
    risk_per_trade=0.005,     # 0.5% of equity to the stop
    max_position_pct=0.50,
    stop_loss_pct=0.010,
    take_profit_pct=0.020,
    max_hold_bars=60,
    allowed_regimes=(Regime.BULL,),
)
result = Backtester(config).run(pair, BreakoutStrategy(lookback=20, volume_multiplier=1.5), regimes)

print(result.report())
for trade in result.trades:
    print(trade.exit_time, trade.exit_reason, round(trade.pnl, 2))
```

A custom strategy is any callable `(index, candles) -> bool` that returns `True`
on a closed candle to request a long entry at the next open:

```python
def rsi_dip(index, candles):
    closes = [c.close for c in candles[max(0, index - 14): index + 1]]
    if len(closes) < 15:
        return False
    gains = sum(max(b - a, 0) for a, b in zip(closes, closes[1:])) / 14
    losses = sum(max(a - b, 0) for a, b in zip(closes, closes[1:])) / 14
    if losses == 0:
        return False
    return 100 - 100 / (1 + gains / losses) < 30

result = Backtester(config).run(pair, rsi_dip, regimes)
```

## What the engine models

| Aspect | Behaviour |
| --- | --- |
| Fees | `fee_rate` per side (default 0.05%), charged on entry and exit notional |
| Slippage | `slippage_bps` per side, applied against the fill (entry higher, exit lower) |
| Position size | `equity * risk_per_trade / (fill * stop_loss_pct)`, capped by `max_position_pct` and available cash |
| Stop / target | Fixed levels from the fill price; stop is evaluated first if both are touched in one candle |
| Gaps | A candle opening beyond the stop fills at the open, not at the stop |
| Time stop | Position closed at the close after `max_hold_bars` bars |
| Regime | `BULL` when `EMA(fast) > EMA(slow)` **and** price is above `EMA(slow)`; entries only in `allowed_regimes` |
| Order floor | Orders below `min_notional` (5,000 KRW, Upbit's KRW minimum) are skipped |
| Position count | One long position at a time, no pyramiding, no shorting |

## Metrics

- **Profit factor (PF)** — gross profit ÷ gross loss. Below 1.0 the strategy
  loses money; the default gate wants ≥ 1.2 after costs.
- **Expectancy** — net PnL ÷ number of trades. Positive expectancy is the
  minimum bar for paper trading; `expectancy_pct` is the same in percent of
  deployed capital.
- **Payoff ratio** — average win ÷ average loss. Compare it with the win rate:
  35% wins need a payoff well above 2.0 to survive 0.20% round-trip costs.
- **Max drawdown** — worst peak-to-trough drop of the equity curve, absolute
  and percent.
- **Win rate, average win/loss, fees paid, best/worst trade** — the rest of the
  picture.

## A sane OOS workflow

1. Freeze the strategy rules and the parameter grid **before** looking at the
   out-of-sample window.
2. Run in-sample (e.g. 6–12 months), pick parameters with PF ≥ 1.2 and
   expectancy > 0 **after** 0.20% round-trip costs.
3. Run the untouched rules on 90–365 days of OOS data. Treat a collapse in PF or
   a jump in drawdown as a rejection, not a tweak opportunity.
4. Check the per-regime table. If nearly all profit comes from `BULL` entries but
   `BEAR` entries bleed, tighten `allowed_regimes` instead of optimising the
   stop.
5. Only then move to paper trading with the same fee and slippage assumptions.

## Limitations

- Long-only spot, one position, full fills (no partial fills or order-book
  depth modelling).
- Fixed stop/target; no trailing stop or position scaling (deliberately, to keep
  the baseline simple and comparable).
- Intraday stop/target order inside a candle is assumed pessimistic; real
  sequencing can differ.
- Synthetic demo data is generated by a random walk and says nothing about any
  real market.

---

## 한국어 요약

업비트 원화 현물 전략을 위한 **비용 반영형 백테스트·검증기**입니다.

- 편도 0.05% 수수료 + 슬리피지(기본 5bp, 왕복 0.20%)를 실제 체결에 반영합니다.
- BTC EMA(20/50) 기준으로 `BULL`/`BEAR` 레짐을 라벨링하고, `BEAR` 구간 진입을
  차단할 수 있습니다. 성과도 레짐별로 따로 집계됩니다.
- 손절·익절·타임스탑, 리스크 균등 사이징(손절폭 기준), 포지션 상한을 지원합니다.
- 총손익, Profit Factor, 승률, MDD, 거래당 기대값을 계산하고, 모의투자 전
  통과 기준(PF ≥ 1.2, 기대값 > 0, 거래 30건 이상)을 함께 출력합니다.
- API 키 없이 `python -m upbit_oos.cli --demo`로 바로 실행할 수 있습니다.

```bash
pip install -e ".[dev]"
python -m upbit_oos.cli --demo
python -m upbit_oos.cli --csv my_5m.csv --btc-csv btc_1h.csv --json report.json
```

이 도구는 매매 봇이 아니며 투자 조언이 아닙니다. 데모 데이터는 합성 데이터입니다.

## License

MIT © 2026 non4566-source
