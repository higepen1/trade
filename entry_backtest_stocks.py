#!/usr/bin/env python3
from __future__ import annotations

import argparse
from datetime import date
from pathlib import Path

from jp_swing_screener.entry_backtest import (
    EntryBacktestConfig,
    run_entry_backtest,
    write_entry_backtest_csv,
    write_entry_backtest_report,
)
from jp_swing_screener.screener import ScreenerConfig, load_price_bars


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="E強相当条件を使った日本株スイング候補の事後検証ツール")
    parser.add_argument("--input", type=Path, required=True, help="日足OHLCV CSV")
    parser.add_argument("--as-of", type=date.fromisoformat, required=True, help="セットアップ基準日 YYYY-MM-DD")
    parser.add_argument("--output-dir", type=Path, default=Path("output"), help="出力先ディレクトリ")
    parser.add_argument("--watchlist-size", type=int, default=15, choices=range(10, 21), metavar="10-20")
    parser.add_argument("--universe-size", type=int, default=100, help="基準日の売買代金上位から評価する銘柄数")
    parser.add_argument("--required-upside", type=float, default=10.0, help="必要上昇余地%%")
    parser.add_argument("--entry-valid-bars", type=int, default=20, help="E強を待つ営業日数")
    parser.add_argument("--atr-stop-multiplier", type=float, default=2.0, help="損切り目安のATR倍率")
    parser.add_argument("--target-gain", type=float, default=10.0, help="利確目安%%")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    screener_config = ScreenerConfig(
        watchlist_size=args.watchlist_size,
        liquidity_universe_size=args.universe_size,
        required_upside_pct=args.required_upside,
    )
    entry_config = EntryBacktestConfig(
        entry_valid_bars=args.entry_valid_bars,
        atr_stop_multiplier=args.atr_stop_multiplier,
        target_gain_pct=args.target_gain,
    )
    bars = load_price_bars(args.input)
    _, results, summaries = run_entry_backtest(bars, args.as_of, screener_config, entry_config)
    write_entry_backtest_csv(args.output_dir / "entry_backtest_results.csv", results)
    write_entry_backtest_report(
        args.output_dir / "entry_backtest_report.md",
        args.as_of,
        args.input,
        results,
        summaries,
        screener_config,
        entry_config,
    )
    print(f"基準日: {args.as_of.isoformat()}")
    print(f"候補銘柄数: {len(results)}")
    print(f"E強発生数: {sum(result.entry_triggered for result in results)}")
    print(f"E強後20営業日評価完了数: {sum(result.return_20d_pct is not None for result in results)}")
    print(f"出力先: {args.output_dir.resolve()}")


if __name__ == "__main__":
    main()

