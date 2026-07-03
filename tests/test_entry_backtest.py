from __future__ import annotations

import csv
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from jp_swing_screener.entry_backtest import (
    EntryBacktestConfig,
    run_entry_backtest,
    write_entry_backtest_csv,
    write_entry_backtest_report,
)
from jp_swing_screener.screener import PriceBar, ScreenerConfig


AS_OF_INDEX = 79


def make_entry_bars(code: str, *, trigger_entry: bool, future_daily_gain: float = 0.01) -> list[PriceBar]:
    bars = []
    close = 1000.0
    current = date(2025, 1, 1)
    for index in range(125):
        if index <= AS_OF_INDEX:
            close *= 1.002
        elif trigger_entry:
            close *= 1 + future_daily_gain
        else:
            close *= 0.995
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


class EntryBacktestTest(unittest.TestCase):
    def test_entry_uses_close_breakout_after_setup_date(self) -> None:
        bars = make_entry_bars("1111", trigger_entry=True, future_daily_gain=0.02)
        as_of = bars[AS_OF_INDEX].trading_date
        screener_config = ScreenerConfig(watchlist_size=10, required_upside_pct=1)
        entry_config = EntryBacktestConfig()
        _, results, summaries = run_entry_backtest(bars, as_of, screener_config, entry_config)

        result = results[0]
        self.assertTrue(result.entry_triggered)
        self.assertEqual(result.entry_wait_bars, 2)
        self.assertEqual(result.entry_date, bars[AS_OF_INDEX + 2].trading_date.isoformat())
        self.assertGreater(result.entry_price, result.setup_high)
        self.assertGreater(result.stop_risk_pct, 0)
        self.assertEqual(summaries[0].entries, 1)

    def test_no_breakout_is_not_entered(self) -> None:
        bars = make_entry_bars("1111", trigger_entry=False)
        as_of = bars[AS_OF_INDEX].trading_date
        screener_config = ScreenerConfig(watchlist_size=10, required_upside_pct=1)
        _, results, _ = run_entry_backtest(bars, as_of, screener_config, EntryBacktestConfig())

        self.assertFalse(results[0].entry_triggered)
        self.assertEqual(results[0].evaluation_status, "未エントリー")
        self.assertIsNone(results[0].entry_price)

    def test_future_data_does_not_change_candidate_score(self) -> None:
        rising = make_entry_bars("1111", trigger_entry=True, future_daily_gain=0.02)
        falling = make_entry_bars("1111", trigger_entry=False)
        as_of = rising[AS_OF_INDEX].trading_date
        screener_config = ScreenerConfig(watchlist_size=10, required_upside_pct=1)
        entry_config = EntryBacktestConfig()

        rising_candidates, _, _ = run_entry_backtest(rising, as_of, screener_config, entry_config)
        falling_candidates, _, _ = run_entry_backtest(falling, as_of, screener_config, entry_config)

        self.assertEqual(rising_candidates[0].score, falling_candidates[0].score)

    def test_entry_outputs_csv_and_report(self) -> None:
        bars = make_entry_bars("1111", trigger_entry=True, future_daily_gain=0.02)
        as_of = bars[AS_OF_INDEX].trading_date
        screener_config = ScreenerConfig(watchlist_size=10, required_upside_pct=1)
        entry_config = EntryBacktestConfig()
        _, results, summaries = run_entry_backtest(bars, as_of, screener_config, entry_config)

        with tempfile.TemporaryDirectory() as directory:
            csv_path = Path(directory) / "entry_backtest_results.csv"
            report_path = Path(directory) / "entry_backtest_report.md"
            write_entry_backtest_csv(csv_path, results)
            write_entry_backtest_report(report_path, as_of, Path("input.csv"), results, summaries, screener_config, entry_config)
            with csv_path.open(encoding="utf-8-sig") as handle:
                row = next(csv.DictReader(handle))
            report = report_path.read_text(encoding="utf-8")

        self.assertIn("E強発生日", row)
        self.assertIn("損切り目安", row)
        self.assertIn("利確目安", row)
        self.assertIn("未来参照防止", report)
        self.assertIn("E弱は使用しません", report)


if __name__ == "__main__":
    unittest.main()

