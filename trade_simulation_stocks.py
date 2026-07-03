#!/usr/bin/env python3
from __future__ import annotations

import argparse
from datetime import date
from pathlib import Path

from jp_swing_screener.screener import ScreenerConfig, load_price_bars
from jp_swing_screener.trade_simulation import (
    TradeSimulationConfig,
    parse_ranks,
    run_trade_simulation,
    write_trade_simulation_csv,
    write_trade_simulation_report,
)


def parse_rank_arg(value: str) -> tuple[str, ...]:
    try:
        return parse_ranks(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from error


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="E強後の利確・損切り先到達ルール検証ツール")
    parser.add_argument("--input", type=Path, required=True, help="日足OHLCV CSV")
    parser.add_argument("--as-of", type=date.fromisoformat, required=True, help="セットアップ基準日 YYYY-MM-DD")
    parser.add_argument("--output-dir", type=Path, default=Path("output"), help="出力先ディレクトリ")
    parser.add_argument("--watchlist-size", type=int, default=15, choices=range(10, 21), metavar="10-20")
    parser.add_argument("--universe-size", type=int, default=100)
    parser.add_argument("--required-upside", type=float, default=10.0, help="スクリーナーの必要上昇余地%%")
    parser.add_argument("--entry-valid-bars", type=int, default=20, help="E強を待つ営業日数")
    parser.add_argument("--holding-limit-bars", type=int, default=20, help="E強後の最大保有営業日数")
    parser.add_argument("--take-profit", type=float, default=10.0, help="利確率%%")
    parser.add_argument("--stop-loss", type=float, default=8.0, help="損切り率%%")
    parser.add_argument("--same-day-policy", choices=["stop_loss", "take_profit"], default="stop_loss")
    parser.add_argument("--rank", type=parse_rank_arg, default=parse_ranks("ALL"), metavar="ALL|A|B|C|A,B", help="検証するランク")
    parser.add_argument("--min-atr-pct", type=float, help="ATR%%下限。例: 3 または 5")
    parser.add_argument("--max-atr-pct", type=float, help="ATR%%上限。例: 5")
    parser.add_argument("--min-volume-spike", type=float, help="出来高急増率下限。例: 1.0")
    parser.add_argument("--change-20d-min", type=float, help="20日騰落率下限%%。例: -20")
    parser.add_argument("--change-20d-max", type=float, help="20日騰落率上限%%。例: 10")
    parser.add_argument("--filter-min-upside", type=float, help="追加の上値余地下限%%。例: 15")
    parser.add_argument("--filter-max-upside", type=float, help="追加の上値余地上限%%。例: 30")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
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
    _, results, summaries = run_trade_simulation(bars, args.as_of, screener_config, simulation_config)
    write_trade_simulation_csv(args.output_dir / "trade_simulation_results.csv", results)
    write_trade_simulation_report(
        args.output_dir / "trade_simulation_report.md",
        args.as_of,
        args.input,
        results,
        summaries,
        screener_config,
        simulation_config,
    )
    print(f"基準日: {args.as_of.isoformat()}")
    print(f"フィルタ通過候補数: {len(results)}")
    print(f"E強発生数: {sum(result.entry_triggered for result in results)}")
    print(f"完了取引数: {sum(result.evaluation_status == '完了' for result in results)}")
    print(f"出力先: {args.output_dir.resolve()}")


if __name__ == "__main__":
    main()
