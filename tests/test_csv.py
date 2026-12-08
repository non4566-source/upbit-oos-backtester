from __future__ import annotations

import csv
from datetime import timezone

from upbit_oos.cli import load_csv, main
from upbit_oos.synthetic import generate_demo_data


def dump(candles, path):
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["timestamp", "open", "high", "low", "close", "volume"])
        for c in candles:
            writer.writerow([c.timestamp.isoformat(), c.open, c.high, c.low, c.close, c.volume])
    return path


def test_load_csv_iso_timestamps(tmp_path):
    candles, _ = generate_demo_data(days=10, seed=1)
    path = dump(candles[:20], tmp_path / "pair.csv")
    loaded = load_csv(str(path))
    assert len(loaded) == 20
    assert loaded[0].timestamp == candles[0].timestamp
    assert loaded[0].close == candles[0].close
    assert loaded[0].volume == candles[0].volume


def test_load_csv_epoch_milliseconds(tmp_path):
    candles, _ = generate_demo_data(days=10, seed=1)
    path = tmp_path / "epoch.csv"
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["time", "open", "high", "low", "close"])
        for c in candles[:5]:
            writer.writerow([int(c.timestamp.timestamp() * 1000), c.open, c.high, c.low, c.close])
    loaded = load_csv(str(path))
    assert loaded[0].timestamp == candles[0].timestamp.astimezone(timezone.utc)
    assert loaded[0].volume == 0.0


def test_cli_runs_on_user_csv_with_btc_reference(tmp_path, capsys):
    pair, btc = generate_demo_data(days=45, seed=5)
    pair_path = dump(pair, tmp_path / "pair.csv")
    btc_path = dump(btc, tmp_path / "btc.csv")
    exit_code = main(["--csv", str(pair_path), "--btc-csv", str(btc_path)])
    out = capsys.readouterr().out
    assert exit_code == 0
    assert "data: " in out
    assert "Backtest summary" in out
