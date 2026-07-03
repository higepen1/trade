from __future__ import annotations

import csv
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from jp_swing_screener.screener import PriceBar, ScreenerConfig
from jp_swing_screener.trade_simulation import TradeSimulationConfig
from jp_swing_screener.walk_forward import (
    generate_as_of_dates,
    run_walk_forward,
    write_walk_forward_csv,
    write_walk_forward_report,
)


def make_walk_forward_bars(code: str, future_gain: float = 0.01) -> list[PriceBar]:
    bars = []
    close = 1000.0
    current = date(2025, 1, 1)
    for index in range(145):
        close *= 1.002 if index < 100 else 1 + future_gain
        bars.append(
            PriceBar(
                trading_date=current + timedelta(days=index),
                code=code,
                name=f"銘柄{code}",
                open=close * 0.99,
                high=close * (1.08 if index == 65 else 1.02),
                low=close * 0.98,
                close=close,
                volume=2_000_000 * (2 if index % 5 == 0 else 1),
            )
        )
    return bars


class WalkForwardTest(unittest.TestCase):
    def test_generates_dates_every_five_or_ten_bars(self) -> None:
        dates = [date(2025, 1, 1) + timedelta(days=index) for index in range(21)]
        self.assertEqual(generate_as_of_dates(dates, dates[0], dates[-1], 5), dates[::5])
        self.assertEqual(generate_as_of_dates(dates, dates[0], dates[-1], 10), dates[::10])
        with self.assertRaises(ValueError):
            generate_as_of_dates(dates, dates[0], dates[-1], 3)

    def test_combines_multiple_as_of_dates_and_summarizes(self) -> None:
        bars = make_walk_forward_bars("1111")
        config = ScreenerConfig(watchlist_size=10, required_upside_pct=1)
        simulation = TradeSimulationConfig()
        start = bars[79].trading_date
        end = bars[89].trading_date
        dates, results, summaries = run_walk_forward(bars, start, end, 5, config, simulation)

        self.assertEqual(len(dates), 3)
        self.assertEqual(len(results), 3)
        self.assertEqual(summaries["overall"][0].candidates, 3)
        self.assertGreaterEqual(summaries["overall"][0].entries, 1)

    def test_future_change_does_not_change_first_snapshot_score(self) -> None:
        rising = make_walk_forward_bars("1111", future_gain=0.02)
        falling = make_walk_forward_bars("1111", future_gain=-0.02)
        config = ScreenerConfig(watchlist_size=10, required_upside_pct=1)
        simulation = TradeSimulationConfig()
        as_of = rising[79].trading_date
        _, rising_results, _ = run_walk_forward(rising, as_of, as_of, 5, config, simulation)
        _, falling_results, _ = run_walk_forward(falling, as_of, as_of, 5, config, simulation)

        self.assertEqual(rising_results[0].score, falling_results[0].score)

    def test_dates_without_enough_history_are_not_counted_as_executed(self) -> None:
        bars = make_walk_forward_bars("1111")
        config = ScreenerConfig(watchlist_size=10, required_upside_pct=1)
        simulation = TradeSimulationConfig()
        dates, _, _ = run_walk_forward(
            bars,
            bars[70].trading_date,
            bars[80].trading_date,
            5,
            config,
            simulation,
        )
        self.assertEqual(dates, [bars[75].trading_date, bars[80].trading_date])

    def test_writes_csv_and_report(self) -> None:
        bars = make_walk_forward_bars("1111")
        config = ScreenerConfig(watchlist_size=10, required_upside_pct=1)
        simulation = TradeSimulationConfig()
        start = bars[79].trading_date
        end = bars[89].trading_date
        dates, results, summaries = run_walk_forward(bars, start, end, 5, config, simulation)
        with tempfile.TemporaryDirectory() as directory:
            csv_path = Path(directory) / "walk_forward_results.csv"
            report_path = Path(directory) / "walk_forward_report.md"
            write_walk_forward_csv(csv_path, results)
            write_walk_forward_report(report_path, Path("input.csv"), start, end, 5, dates, summaries, config, simulation)
            with csv_path.open(encoding="utf-8-sig") as handle:
                row = next(csv.DictReader(handle))
            report = report_path.read_text(encoding="utf-8")
        self.assertIn("基準日", row)
        self.assertIn("trade_return_pct", row)
        self.assertIn("## ATR%別成績", report)
        self.assertIn("## 銘柄別成績", report)
        self.assertIn("未来参照防止", report)


if __name__ == "__main__":
    unittest.main()
