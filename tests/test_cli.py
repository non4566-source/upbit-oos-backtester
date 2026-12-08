from __future__ import annotations

import csv
import json

from upbit_oos.cli import main


def test_cli_without_arguments_prints_help(capsys):
    assert main([]) == 0
    out = capsys.readouterr().out
    assert "Cost-aware OOS backtester" in out


def test_demo_runs_and_writes_reports(tmp_path, capsys):
    json_path = tmp_path / "report.json"
    trades_path = tmp_path / "trades.csv"
    exit_code = main(
        [
            "--demo",
            "--days",
            "40",
            "--json",
            str(json_path),
            "--trades-csv",
            str(trades_path),
        ]
    )
    out = capsys.readouterr().out
    assert exit_code == 0
    assert "Backtest summary" in out
    assert "Acceptance gates" in out
    assert "regime filter OFF" in out

    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload["config"]["fee_rate"] == 0.0005
    assert set(payload["metrics"]) >= {"trades", "profit_factor", "expectancy", "max_drawdown_pct"}
    assert isinstance(payload["trades"], list)

    with trades_path.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == len(payload["trades"])


def test_no_regime_filter_flag_allows_bear_entries(tmp_path, capsys):
    json_path = tmp_path / "all.json"
    exit_code = main(["--demo", "--days", "40", "--no-regime-filter", "--json", str(json_path)])
    capsys.readouterr()
    assert exit_code == 0
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload["config"]["allowed_regimes"] == ["BULL", "BEAR", "UNKNOWN"]
