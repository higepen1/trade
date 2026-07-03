#!/usr/bin/env python3
from __future__ import annotations

import argparse
from pathlib import Path

from jp_swing_screener.screener import (
    ScreenerConfig,
    load_price_bars,
    screen_stocks,
    write_csv,
    write_report,
    write_tv_watchlist,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="日本株スイング用ウォッチリスト作成ツール")
    parser.add_argument("--input", type=Path, required=True, help="日足OHLCV CSV")
    parser.add_argument("--output-dir", type=Path, default=Path("output"), help="出力先ディレクトリ")
    parser.add_argument("--watchlist-size", type=int, default=15, choices=range(10, 21), metavar="10-20")
    parser.add_argument("--universe-size", type=int, default=100, help="前日売買代金上位から評価する銘柄数")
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
    results, watchlist = screen_stocks(bars, config)
    write_csv(args.output_dir / "screening_all.csv", results)
    write_csv(args.output_dir / "tradingview_watchlist.csv", watchlist)
    write_csv(args.output_dir / "excluded_stocks.csv", [result for result in results if result.exclusion_reason != "-"])
    write_tv_watchlist(args.output_dir / "tradingview_watchlist.txt", watchlist)
    write_report(args.output_dir / "report.md", results, watchlist, args.input)
    print(f"評価銘柄数: {len(results)}")
    print(f"ウォッチリスト採用数: {len(watchlist)}")
    print(f"出力先: {args.output_dir.resolve()}")


if __name__ == "__main__":
    main()
