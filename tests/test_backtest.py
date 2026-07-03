from __future__ import annotations

import csv
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from jp_swing_screener.backtest import run_backtest, write_backtest_csv, write_backtest_report
from jp_swing_screener.screener import PriceBar, ScreenerConfig


AS_OF_INDEX = 79


def make_backtest_bars(code: str, *, future_daily_gain: float = 0.01) -> list[PriceBar]:
    bars = []
    close = 1000.0
    current = date(2025, 1, 1)
    for index in range(105):
        daily_gain = 0.002 if index <= AS_OF_INDEX else future_daily_gain
        close *= 1 + daily_gain
        bars.append(
            PriceBar(
                trading_date=current + timedelta(days=index),
                code=code,
                name=f"銘柄{code}",
                open=close * 0.99,
                high=close * (1.08 if index == 65 else 1.02),
                low=close * 0.98,
                close=close,
                volume=2_000_000 * (2 if index == AS_OF_INDEX else 1),
            )
        )
    return bars


class BacktestTest(unittest.TestCase):
    def test_future_data_does_not_change_screening_score(self) -> None:
        rising = make_backtest_bars("1111", future_daily_gain=0.02)
        falling = make_backtest_bars("1111", future_daily_gain=-0.02)
        as_of = rising[AS_OF_INDEX].trading_date
        config = ScreenerConfig(watchlist_size=10, required_upside_pct=1)

        rising_candidates, rising_results, _ = run_backtest(rising, as_of, config)
        falling_candidates, falling_results, _ = run_backtest(falling, as_of, config)

        self.assertEqual(rising_candidates[0].score, falling_candidates[0].score)
        self.assertGreater(rising_results[0].return_20d_pct, 0)
        self.assertLess(falling_results[0].return_20d_pct, 0)

    def test_backtest_calculates_thresholds_and_rank_summary(self) -> None:
        bars = make_backtest_bars("1111", future_daily_gain=0.02)
        as_of = bars[AS_OF_INDEX].trading_date
        config = ScreenerConfig(watchlist_size=10, required_upside_pct=1)
        _, results, summaries = run_backtest(bars, as_of, config)

        self.assertEqual(results[0].evaluation_status, "完了")
        self.assertTrue(results[0].hit_plus_10_pct)
        self.assertFalse(results[0].hit_minus_5_pct)
        self.assertEqual(summaries[0].completed_20d, 1)
        self.assertEqual(summaries[0].win_rate_20d_pct, 100)

    def test_backtest_outputs_csv_and_report(self) -> None:
        bars = make_backtest_bars("1111", future_daily_gain=0.01)
        as_of = bars[AS_OF_INDEX].trading_date
        config = ScreenerConfig(watchlist_size=10, required_upside_pct=1)
        _, results, summaries = run_backtest(bars, as_of, config)

        with tempfile.TemporaryDirectory() as directory:
            csv_path = Path(directory) / "backtest_results.csv"
            report_path = Path(directory) / "backtest_report.md"
            write_backtest_csv(csv_path, results)
            write_backtest_report(report_path, as_of, Path("input.csv"), results, summaries, config)
            with csv_path.open(encoding="utf-8-sig") as handle:
                row = next(csv.DictReader(handle))
            report = report_path.read_text(encoding="utf-8")

        self.assertIn("20営業日後リターン%", row)
        self.assertIn("+10%到達", row)
        self.assertIn("未来参照防止", report)
        self.assertIn("## ランク別集計", report)


if __name__ == "__main__":
    unittest.main()
