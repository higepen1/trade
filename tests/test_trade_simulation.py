from __future__ import annotations

import csv
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from jp_swing_screener.screener import PriceBar, ScreenerConfig
from jp_swing_screener.trade_simulation import (
    TradeSimulationConfig,
    candidate_matches_filters,
    parse_ranks,
    run_trade_simulation,
    write_trade_simulation_csv,
    write_trade_simulation_report,
)


AS_OF_INDEX = 79


def make_trade_bars(code: str, outcome: str) -> list[PriceBar]:
    bars = []
    close = 1000.0
    current = date(2025, 1, 1)
    entry_price = None
    for index in range(125):
        if index <= AS_OF_INDEX:
            close *= 1.002
        elif index == AS_OF_INDEX + 1:
            close *= 1.03
            entry_price = close
        open_price = close * 0.995
        high = close * 1.01
        low = close * 0.99
        if index == 65:
            high = close * 1.08
        if index == AS_OF_INDEX + 2 and entry_price is not None:
            if outcome in ("take_profit", "both"):
                high = entry_price * 1.11
            if outcome in ("stop_loss", "both"):
                low = entry_price * 0.91
        bars.append(
            PriceBar(
                trading_date=current + timedelta(days=index),
                code=code,
                name=f"銘柄{code}",
                open=open_price,
                high=max(high, open_price, close),
                low=min(low, open_price, close),
                close=close,
                volume=2_000_000 * (2 if index == AS_OF_INDEX else 1),
            )
        )
    return bars


class TradeSimulationTest(unittest.TestCase):
    def test_parses_multiple_ranks(self) -> None:
        self.assertEqual(parse_ranks("A,B"), ("A", "B"))
        self.assertEqual(parse_ranks("all"), ("A", "B", "C"))
        with self.assertRaises(ValueError):
            parse_ranks("A,D")

    def setUp(self) -> None:
        self.screener_config = ScreenerConfig(watchlist_size=10, required_upside_pct=1)
        self.as_of = make_trade_bars("1111", "timeout")[AS_OF_INDEX].trading_date

    def run_outcome(self, outcome: str, config: TradeSimulationConfig | None = None):
        _, results, summaries = run_trade_simulation(
            make_trade_bars("1111", outcome),
            self.as_of,
            self.screener_config,
            config or TradeSimulationConfig(),
        )
        return results[0], summaries[0]

    def test_take_profit_is_recorded_when_reached_first(self) -> None:
        result, summary = self.run_outcome("take_profit")
        self.assertEqual(result.exit_type, "take_profit")
        self.assertEqual(result.trade_return_pct, 10)
        self.assertEqual(result.holding_days, 1)
        self.assertLessEqual(result.max_drawdown_pct, 0)
        self.assertEqual(summary.take_profit_rate_pct, 100)

    def test_stop_loss_is_recorded_when_reached_first(self) -> None:
        result, summary = self.run_outcome("stop_loss")
        self.assertEqual(result.exit_type, "stop_loss")
        self.assertEqual(result.trade_return_pct, -8)
        self.assertEqual(summary.stop_loss_rate_pct, 100)

    def test_same_day_both_hit_defaults_to_stop_loss(self) -> None:
        result, _ = self.run_outcome("both")
        self.assertTrue(result.same_day_both_hit)
        self.assertEqual(result.exit_type, "stop_loss")

    def test_no_threshold_hit_exits_after_20_days(self) -> None:
        result, summary = self.run_outcome("timeout")
        self.assertEqual(result.exit_type, "time_exit")
        self.assertEqual(result.holding_days, 20)
        self.assertEqual(summary.time_exit_rate_pct, 100)

    def test_candidate_filters_can_exclude_result(self) -> None:
        candidates, _, _ = run_trade_simulation(
            make_trade_bars("1111", "timeout"),
            self.as_of,
            self.screener_config,
            TradeSimulationConfig(),
        )
        candidate = candidates[0]
        self.assertTrue(candidate_matches_filters(candidate, TradeSimulationConfig(min_atr_pct=candidate.atr_pct)))
        self.assertFalse(candidate_matches_filters(candidate, TradeSimulationConfig(min_atr_pct=candidate.atr_pct + 0.01)))
        self.assertFalse(candidate_matches_filters(candidate, TradeSimulationConfig(max_atr_pct=candidate.atr_pct - 0.01)))
        self.assertFalse(candidate_matches_filters(candidate, TradeSimulationConfig(min_volume_spike_ratio=candidate.volume_spike_ratio + 0.01)))
        self.assertFalse(candidate_matches_filters(candidate, TradeSimulationConfig(change_20d_min_pct=candidate.change_20d_pct + 0.01)))
        self.assertFalse(candidate_matches_filters(candidate, TradeSimulationConfig(change_20d_max_pct=candidate.change_20d_pct - 0.01)))
        self.assertFalse(candidate_matches_filters(candidate, TradeSimulationConfig(min_upside_pct=candidate.upside_pct + 0.01)))
        self.assertFalse(candidate_matches_filters(candidate, TradeSimulationConfig(max_upside_pct=candidate.upside_pct - 0.01)))
        self.assertFalse(candidate_matches_filters(candidate, TradeSimulationConfig(ranks=("A",)) if candidate.rank != "A" else TradeSimulationConfig(ranks=("B",))))

    def test_future_outcome_does_not_change_candidate_score(self) -> None:
        take_profit_candidates, _, _ = run_trade_simulation(
            make_trade_bars("1111", "take_profit"),
            self.as_of,
            self.screener_config,
            TradeSimulationConfig(),
        )
        stop_loss_candidates, _, _ = run_trade_simulation(
            make_trade_bars("1111", "stop_loss"),
            self.as_of,
            self.screener_config,
            TradeSimulationConfig(),
        )
        self.assertEqual(take_profit_candidates[0].score, stop_loss_candidates[0].score)

    def test_writes_csv_and_report(self) -> None:
        config = TradeSimulationConfig()
        _, results, summaries = run_trade_simulation(make_trade_bars("1111", "take_profit"), self.as_of, self.screener_config, config)
        with tempfile.TemporaryDirectory() as directory:
            csv_path = Path(directory) / "trade_simulation_results.csv"
            report_path = Path(directory) / "trade_simulation_report.md"
            write_trade_simulation_csv(csv_path, results)
            write_trade_simulation_report(report_path, self.as_of, Path("input.csv"), results, summaries, self.screener_config, config)
            with csv_path.open(encoding="utf-8-sig") as handle:
                row = next(csv.DictReader(handle))
            report = report_path.read_text(encoding="utf-8")
        self.assertEqual(row["exit_type"], "take_profit")
        self.assertIn("trade_return_pct", row)
        self.assertIn("同日利確・損切り到達時", report)
        self.assertIn("自動売買", report)


if __name__ == "__main__":
    unittest.main()
