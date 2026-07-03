#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
from dataclasses import asdict, dataclass, fields
from datetime import date
from pathlib import Path

from jp_swing_screener.screener import ScreenerConfig, load_price_bars
from jp_swing_screener.trade_simulation import TradeSimulationConfig, parse_ranks
from jp_swing_screener.walk_forward import PerformanceSummary, run_walk_forward


PATTERNS = [
    ("TP8_SL6", 8.0, 6.0),
    ("TP10_SL6", 10.0, 6.0),
    ("TP10_SL8", 10.0, 8.0),
    ("TP12_SL8", 12.0, 8.0),
    ("TP15_SL8", 15.0, 8.0),
]


@dataclass
class PatternComparison:
    pattern: str
    take_profit_pct: float
    stop_loss_pct: float
    executed_as_of_dates: int
    candidates: int
    entries: int
    completed_trades: int
    win_rate_pct: float | None
    avg_trade_return_pct: float | None
    median_trade_return_pct: float | None
    take_profit_rate_pct: float | None
    stop_loss_rate_pct: float | None
    time_exit_rate_pct: float | None
    avg_holding_days: float | None
    max_drawdown_pct: float | None
    promising: bool = False
    criteria_reason: str = ""


def parse_rank_arg(value: str) -> tuple[str, ...]:
    try:
        return parse_ranks(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from error


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="E強後戦略の利確・損切りパターン比較")
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--start-date", type=date.fromisoformat, required=True)
    parser.add_argument("--end-date", type=date.fromisoformat, required=True)
    parser.add_argument("--step-bars", type=int, choices=[5, 10], default=5)
    parser.add_argument("--output-dir", type=Path, default=Path("output"))
    parser.add_argument("--watchlist-size", type=int, default=15, choices=range(10, 21), metavar="10-20")
    parser.add_argument("--universe-size", type=int, default=100)
    parser.add_argument("--required-upside", type=float, default=10.0)
    parser.add_argument("--entry-valid-bars", type=int, default=20)
    parser.add_argument("--holding-limit-bars", type=int, default=20)
    parser.add_argument("--same-day-policy", choices=["stop_loss", "take_profit"], default="stop_loss")
    parser.add_argument("--rank", type=parse_rank_arg, default=parse_ranks("A"), metavar="ALL|A|B|C|A,B")
    parser.add_argument("--min-atr-pct", type=float, default=3.0)
    parser.add_argument("--max-atr-pct", type=float, default=5.0)
    parser.add_argument("--min-volume-spike", type=float, default=1.5)
    parser.add_argument("--change-20d-min", type=float, default=0.0)
    parser.add_argument("--change-20d-max", type=float, default=10.0)
    parser.add_argument("--filter-min-upside", type=float, default=15.0)
    parser.add_argument("--filter-max-upside", type=float, default=30.0)
    return parser.parse_args()


def compare_patterns(args: argparse.Namespace) -> tuple[list[PatternComparison], PatternComparison | None]:
    if args.start_date > args.end_date:
        raise SystemExit("--start-dateは--end-date以前にしてください")
    screener_config = ScreenerConfig(
        watchlist_size=args.watchlist_size,
        liquidity_universe_size=args.universe_size,
        required_upside_pct=args.required_upside,
    )
    bars = load_price_bars(args.input)
    comparisons = []
    for pattern, take_profit_pct, stop_loss_pct in PATTERNS:
        simulation_config = TradeSimulationConfig(
            entry_valid_bars=args.entry_valid_bars,
            holding_limit_bars=args.holding_limit_bars,
            take_profit_pct=take_profit_pct,
            stop_loss_pct=stop_loss_pct,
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
        as_of_dates, _, summaries = run_walk_forward(
            bars,
            args.start_date,
            args.end_date,
            args.step_bars,
            screener_config,
            simulation_config,
        )
        comparisons.append(_comparison(pattern, take_profit_pct, stop_loss_pct, len(as_of_dates), summaries["overall"][0]))
    completed = [item for item in comparisons if item.completed_trades > 0 and item.avg_trade_return_pct is not None]
    best = max(completed, key=lambda item: item.avg_trade_return_pct) if completed else None
    return comparisons, best


def _comparison(
    pattern: str,
    take_profit_pct: float,
    stop_loss_pct: float,
    executed_as_of_dates: int,
    summary: PerformanceSummary,
) -> PatternComparison:
    comparison = PatternComparison(
        pattern=pattern,
        take_profit_pct=take_profit_pct,
        stop_loss_pct=stop_loss_pct,
        executed_as_of_dates=executed_as_of_dates,
        candidates=summary.candidates,
        entries=summary.entries,
        completed_trades=summary.completed_trades,
        win_rate_pct=summary.win_rate_pct,
        avg_trade_return_pct=summary.avg_trade_return_pct,
        median_trade_return_pct=summary.median_trade_return_pct,
        take_profit_rate_pct=summary.take_profit_rate_pct,
        stop_loss_rate_pct=summary.stop_loss_rate_pct,
        time_exit_rate_pct=summary.time_exit_rate_pct,
        avg_holding_days=summary.avg_holding_days,
        max_drawdown_pct=summary.max_drawdown_pct,
    )
    comparison.promising, comparison.criteria_reason = _evaluate_promising(comparison)
    return comparison


def _evaluate_promising(comparison: PatternComparison) -> tuple[bool, str]:
    checks = [
        (comparison.completed_trades >= 20, "完了取引数20件以上"),
        (comparison.avg_trade_return_pct is not None and comparison.avg_trade_return_pct >= 1.5, "平均損益+1.5%以上"),
        (comparison.median_trade_return_pct is not None and comparison.median_trade_return_pct >= 0, "中央損益0%以上"),
        (comparison.stop_loss_rate_pct is not None and comparison.stop_loss_rate_pct <= 35, "損切り率35%以下"),
        (comparison.max_drawdown_pct is not None and comparison.max_drawdown_pct >= -10, "最大DD-10%以内"),
    ]
    failed = [label for passed, label in checks if not passed]
    return not failed, "全基準を満たす" if not failed else "未達: " + "、".join(failed)


def write_comparison_csv(path: Path, comparisons: list[PatternComparison]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    columns = [field.name for field in fields(PatternComparison)]
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        for item in comparisons:
            writer.writerow(asdict(item))


def write_comparison_report(
    path: Path,
    args: argparse.Namespace,
    comparisons: list[PatternComparison],
    best: PatternComparison | None,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# E強後 利確・損切りパターン比較",
        "",
        "このレポートは自動売買の推奨ではありません。指定フィルタでE強後の決済ルールを比較した事後検証です。",
        "",
        f"- 入力CSV: `{args.input}`",
        f"- 指定期間: `{args.start_date.isoformat()}` 〜 `{args.end_date.isoformat()}`",
        f"- 基準日間隔: {args.step_bars}営業日",
        f"- ランク: `{','.join(args.rank)}`",
        f"- ATR%: {args.min_atr_pct:.2f}% 〜 {args.max_atr_pct:.2f}%",
        f"- 出来高急増率: {args.min_volume_spike:.2f}以上",
        f"- 20日騰落率: {args.change_20d_min:.2f}% 〜 {args.change_20d_max:.2f}%",
        f"- 上値余地: {args.filter_min_upside:.2f}% 〜 {args.filter_max_upside:.2f}%",
        f"- 同日利確・損切り到達時: `{args.same_day_policy}`優先",
        "- 未来参照防止: 各基準日の候補抽出とフィルタには、その基準日以前のOHLCVだけを使用",
        "- 有望判定: 完了取引数20件以上、平均損益+1.5%以上、中央損益0%以上、損切り率35%以下、最大DD-10%以内",
        "",
        "## 比較結果",
        "",
        "|パターン|利確%|損切り%|基準日数|候補数|E強発生数|完了取引数|勝率%|平均損益%|中央損益%|利確率%|損切り率%|タイムアウト率%|平均保有日数|最大DD%|有望判定|",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for item in comparisons:
        lines.append(
            f"|{item.pattern}|{item.take_profit_pct:.2f}|{item.stop_loss_pct:.2f}|{item.executed_as_of_dates}|"
            f"{item.candidates}|{item.entries}|{item.completed_trades}|{_fmt(item.win_rate_pct)}|"
            f"{_fmt(item.avg_trade_return_pct)}|{_fmt(item.median_trade_return_pct)}|"
            f"{_fmt(item.take_profit_rate_pct)}|{_fmt(item.stop_loss_rate_pct)}|"
            f"{_fmt(item.time_exit_rate_pct)}|{_fmt(item.avg_holding_days)}|{_fmt(item.max_drawdown_pct)}|"
            f"{'有望' if item.promising else item.criteria_reason}|"
        )
    lines.extend(["", "## 最良パターン", ""])
    if best is None:
        lines.append("完了取引がないため、最良パターンを判定できません。")
    else:
        lines.append(
            f"平均損益が最も高いのは`{best.pattern}`です。"
            f"平均損益は`{best.avg_trade_return_pct:.2f}%`、完了取引数は`{best.completed_trades}`件、"
            f"勝率は`{_fmt(best.win_rate_pct)}%`です。"
        )
        if best.completed_trades < 30:
            lines.append("")
            lines.append(
                f"警告: 完了取引数が`{best.completed_trades}`件しかありません。"
                "標本が少ないため、現時点では優位性を判断できません。期間、対象銘柄、基準日を増やして再検証してください。"
            )
    lines.extend(
        [
            "",
            "## 注意事項",
            "",
            "- 最良判定は平均損益だけで比較しています。取引件数、最大DD、中央値、期間依存性も確認してください。",
            "- 日足OHLCVで同日に利確線と損切り線へ到達した場合、初期値は保守的に損切り優先です。",
            "- 同一銘柄が複数基準日で候補になる場合、それぞれ独立した検証行として扱います。",
            "- 手数料、税金、スリッページ、決算日、流動性は反映していません。",
            "",
        ]
    )
    path.write_text("\n".join(lines), encoding="utf-8")


def _fmt(value: float | None) -> str:
    return "-" if value is None else f"{value:.2f}"


def main() -> None:
    args = parse_args()
    comparisons, best = compare_patterns(args)
    write_comparison_csv(args.output_dir / "trade_pattern_comparison.csv", comparisons)
    write_comparison_report(args.output_dir / "trade_pattern_comparison_report.md", args, comparisons, best)
    print(f"比較パターン数: {len(comparisons)}")
    print(f"最良パターン: {best.pattern if best else '-'}")
    print(f"出力先: {args.output_dir.resolve()}")


if __name__ == "__main__":
    main()
