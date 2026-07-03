from __future__ import annotations

import tempfile
import unittest
import csv
from datetime import date, timedelta
from pathlib import Path

from jp_swing_screener.screener import (
    PriceBar,
    ScreenerConfig,
    rank_for_score,
    screen_stocks,
    write_csv,
    write_report,
)


def make_bars(code: str, *, volume: int = 1_000_000, daily_gain: float = 0.002) -> list[PriceBar]:
    bars = []
    close = 1000.0
    current = date(2025, 1, 1)
    for index in range(90):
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
                volume=volume * (2 if index == 89 else 1),
            )
        )
    return bars


class ScreenerTest(unittest.TestCase):
    def test_rank_boundaries(self) -> None:
        self.assertEqual(rank_for_score(75), "A")
        self.assertEqual(rank_for_score(60), "B")
        self.assertEqual(rank_for_score(59.9), "C")

    def test_screening_returns_liquid_watchlist(self) -> None:
        config = ScreenerConfig(watchlist_size=10, required_upside_pct=1)
        results, watchlist = screen_stocks(make_bars("1111") + make_bars("2222", volume=20_000), config)
        self.assertEqual(len(results), 2)
        self.assertEqual([item.code for item in watchlist], ["1111"])
        self.assertTrue(watchlist[0].eligible)
        self.assertGreater(watchlist[0].volume_spike_ratio, 1)

    def test_report_contains_guardrail(self) -> None:
        config = ScreenerConfig(watchlist_size=10, required_upside_pct=1)
        results, watchlist = screen_stocks(make_bars("1111"), config)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.md"
            write_report(path, results, watchlist, Path("input.csv"))
            report = path.read_text(encoding="utf-8")
        self.assertIn("自動売買指示ではありません", report)
        self.assertIn("家庭用資金", report)
        self.assertIn("## スコア内訳", report)
        self.assertIn("## 除外銘柄", report)

    def test_long_term_decline_is_not_added_to_watchlist(self) -> None:
        config = ScreenerConfig(watchlist_size=10, required_upside_pct=1)
        results, watchlist = screen_stocks(make_bars("1111", daily_gain=-0.01), config)
        self.assertFalse(results[0].eligible)
        self.assertEqual(watchlist, [])
        self.assertIn("75日線を大幅に下回る", results[0].notes)

    def test_csv_contains_score_breakdown_and_tse_code(self) -> None:
        config = ScreenerConfig(watchlist_size=10, required_upside_pct=1)
        _, watchlist = screen_stocks(make_bars("1111"), config)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "watchlist.csv"
            write_csv(path, watchlist)
            with path.open(encoding="utf-8-sig") as handle:
                row = next(csv.DictReader(handle))
        self.assertIn("liquidity_score", row)
        self.assertIn("penalty_score", row)
        self.assertEqual(row["TradingViewウォッチリスト用コード"], "TSE:1111")


if __name__ == "__main__":
    unittest.main()
