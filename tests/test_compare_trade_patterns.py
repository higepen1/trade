from __future__ import annotations

import argparse
import csv
import tempfile
import unittest
from pathlib import Path

from compare_trade_patterns import PATTERNS, PatternComparison, write_comparison_csv, write_comparison_report


class CompareTradePatternsTest(unittest.TestCase):
    def test_has_requested_patterns(self) -> None:
        self.assertEqual(
            PATTERNS,
            [
                ("TP8_SL6", 8.0, 6.0),
                ("TP10_SL6", 10.0, 6.0),
                ("TP10_SL8", 10.0, 8.0),
                ("TP12_SL8", 12.0, 8.0),
                ("TP15_SL8", 15.0, 8.0),
            ],
        )

    def test_writes_comparison_outputs(self) -> None:
        comparison = PatternComparison(
            pattern="TP10_SL8",
            take_profit_pct=10,
            stop_loss_pct=8,
            executed_as_of_dates=3,
            candidates=5,
            entries=4,
            completed_trades=4,
            win_rate_pct=50,
            avg_trade_return_pct=1,
            median_trade_return_pct=1,
            take_profit_rate_pct=50,
            stop_loss_rate_pct=25,
            time_exit_rate_pct=25,
            avg_holding_days=10,
            max_drawdown_pct=-8,
        )
        args = argparse.Namespace(
            input=Path("input.csv"),
            start_date=__import__("datetime").date(2025, 1, 1),
            end_date=__import__("datetime").date(2025, 2, 1),
            step_bars=5,
            rank=("A", "B"),
            min_atr_pct=3,
            max_atr_pct=5,
            min_volume_spike=1.5,
            change_20d_min=0,
            change_20d_max=10,
            filter_min_upside=15,
            filter_max_upside=30,
            same_day_policy="stop_loss",
        )
        with tempfile.TemporaryDirectory() as directory:
            csv_path = Path(directory) / "comparison.csv"
            report_path = Path(directory) / "report.md"
            write_comparison_csv(csv_path, [comparison])
            write_comparison_report(report_path, args, [comparison], comparison)
            with csv_path.open(encoding="utf-8-sig") as handle:
                row = next(csv.DictReader(handle))
            report = report_path.read_text(encoding="utf-8")
        self.assertEqual(row["pattern"], "TP10_SL8")
        self.assertIn("## 最良パターン", report)
        self.assertIn("ATR%: 3.00% 〜 5.00%", report)
        self.assertIn("ランク: `A,B`", report)
        self.assertIn("標本が少ない", report)


if __name__ == "__main__":
    unittest.main()
