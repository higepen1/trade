#!/usr/bin/env python3
from __future__ import annotations

import argparse
from datetime import date
from pathlib import Path

from jp_swing_screener.backtest import run_backtest, write_backtest_csv, write_backtest_report
from jp_swing_screener.screener import ScreenerConfig, load_price_bars


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="日本株スイング候補の事後検証ツール")
    parser.add_argument("--input", type=Path, required=True, help="日足OHLCV CSV")
    parser.add_argument("--as-of", type=date.fromisoformat, required=True, help="基準日 YYYY-MM-DD")
    parser.add_argument("--output-dir", type=Path, default=Path("output"), help="出力先ディレクトリ")
    parser.add_argument("--watchlist-size", type=int, default=15, choices=range(10, 21), metavar="10-20")
    parser.add_argument("--universe-size", type=int, default=100, help="基準日の売買代金上位から評価する銘柄数")
    parser.add_argument("--required-upside", type=float, default=10.0, help="必要上昇余地%%")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    config = ScreenerConfig(
        watchlist_size=args.watchlist_size,
        liquidity_universe_size=args.universe_size,
        required_upside_pct=args.required_upside,
    )
    bars = load_price_bars(args.input)
    _, results, summaries = run_backtest(bars, args.as_of, config)
    write_backtest_csv(args.output_dir / "backtest_results.csv", results)
    write_backtest_report(args.output_dir / "backtest_report.md", args.as_of, args.input, results, summaries, config)
    print(f"基準日: {args.as_of.isoformat()}")
    print(f"候補銘柄数: {len(results)}")
    print(f"20営業日評価完了数: {sum(result.return_20d_pct is not None for result in results)}")
    print(f"出力先: {args.output_dir.resolve()}")


if __name__ == "__main__":
    main()
