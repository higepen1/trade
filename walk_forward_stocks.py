#!/usr/bin/env python3
from __future__ import annotations

import argparse
from datetime import date
from pathlib import Path

from jp_swing_screener.screener import ScreenerConfig, load_price_bars
from jp_swing_screener.trade_simulation import TradeSimulationConfig, parse_ranks
from jp_swing_screener.walk_forward import run_walk_forward, write_walk_forward_csv, write_walk_forward_report


def parse_rank_arg(value: str) -> tuple[str, ...]:
    try:
        return parse_ranks(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from error


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="E強後戦略の複数基準日ウォークフォワード検証")
    parser.add_argument("--input", type=Path, required=True, help="日足OHLCV CSV")
    parser.add_argument("--start-date", type=date.fromisoformat, required=True, help="開始日 YYYY-MM-DD")
    parser.add_argument("--end-date", type=date.fromisoformat, required=True, help="終了日 YYYY-MM-DD")
    parser.add_argument("--step-bars", type=int, choices=[5, 10], default=5, help="基準日の営業日間隔")
    parser.add_argument("--output-dir", type=Path, default=Path("output"))
    parser.add_argument("--watchlist-size", type=int, default=15, choices=range(10, 21), metavar="10-20")
    parser.add_argument("--universe-size", type=int, default=100)
    parser.add_argument("--required-upside", type=float, default=10.0)
    parser.add_argument("--entry-valid-bars", type=int, default=20)
    parser.add_argument("--holding-limit-bars", type=int, default=20)
    parser.add_argument("--take-profit", type=float, default=10.0)
    parser.add_argument("--stop-loss", type=float, default=8.0)
    parser.add_argument("--same-day-policy", choices=["stop_loss", "take_profit"], default="stop_loss")
    parser.add_argument("--rank", type=parse_rank_arg, default=parse_ranks("ALL"), metavar="ALL|A|B|C|A,B")
    parser.add_argument("--min-atr-pct", type=float)
    parser.add_argument("--max-atr-pct", type=float)
    parser.add_argument("--min-volume-spike", type=float)
    parser.add_argument("--change-20d-min", type=float)
    parser.add_argument("--change-20d-max", type=float)
    parser.add_argument("--filter-min-upside", type=float)
    parser.add_argument("--filter-max-upside", type=float)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if args.start_date > args.end_date:
        raise SystemExit("--start-dateは--end-date以前にしてください")
    screener_config = ScreenerConfig(
        watchlist_size=args.watchlist_size,
        liquidity_universe_size=args.universe_size,
        required_upside_pct=args.required_upside,
    )
    simulation_config = TradeSimulationConfig(
        entry_valid_bars=args.entry_valid_bars,
        holding_limit_bars=args.holding_limit_bars,
        take_profit_pct=args.take_profit,
        stop_loss_pct=args.stop_loss,
        same_day_policy=args.same_day_policy,
        ranks=args.rank,
        min_atr_pct=args.min_atr_pct,
        max_atr_pct=args.max_atr_pct,
        min_volume_spike_ratio=args.min_volume_spike,
        change_20d_min_pct=args.change_20d_min,
        change_20d_max_pct=args.change_20d_max,
        min_upside_pct=args.filter_min_upside,
        max_upside_pct=args.filter_max_upside,
    )
    bars = load_price_bars(args.input)
    as_of_dates, results, summaries = run_walk_forward(
        bars,
        args.start_date,
        args.end_date,
        args.step_bars,
        screener_config,
        simulation_config,
    )
    write_walk_forward_csv(args.output_dir / "walk_forward_results.csv", results)
    write_walk_forward_report(
        args.output_dir / "walk_forward_report.md",
        args.input,
        args.start_date,
        args.end_date,
        args.step_bars,
        as_of_dates,
        summaries,
        screener_config,
        simulation_config,
    )
    overall = summaries["overall"][0]
    print(f"実行基準日数: {len(as_of_dates)}")
    print(f"総候補数: {overall.candidates}")
    print(f"E強発生数: {overall.entries}")
    print(f"完了取引数: {overall.completed_trades}")
    print(f"出力先: {args.output_dir.resolve()}")


if __name__ == "__main__":
    main()
