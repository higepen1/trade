from __future__ import annotations

import csv
from dataclasses import asdict, dataclass, fields
from datetime import date
from pathlib import Path
from statistics import mean, median
from typing import Callable, Iterable

from jp_swing_screener.screener import PriceBar, ScreenerConfig
from jp_swing_screener.trade_simulation import (
    TradeSimulationConfig,
    TradeSimulationResult,
    run_trade_simulation,
)


@dataclass
class PerformanceSummary:
    group: str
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


@dataclass
class WalkForwardResult:
    as_of_date: str
    rank: str
    score: float
    code: str
    name: str
    tv_code: str
    atr_pct: float
    volume_spike_ratio: float
    change_20d_pct: float
    upside_pct: float
    setup_high: float
    entry_triggered: bool
    entry_date: str
    entry_price: float | None
    take_profit_price: float | None
    stop_loss_price: float | None
    exit_type: str
    exit_date: str
    exit_price: float | None
    trade_return_pct: float | None
    holding_days: int | None
    max_drawdown_pct: float | None
    same_day_both_hit: bool
    evaluation_status: str


def generate_as_of_dates(
    trading_dates: Iterable[date],
    start_date: date,
    end_date: date,
    step_bars: int,
) -> list[date]:
    if step_bars not in (5, 10):
        raise ValueError("step_barsは5または10にしてください")
    dates = sorted(item for item in set(trading_dates) if start_date <= item <= end_date)
    return dates[::step_bars]


def run_walk_forward(
    bars: Iterable[PriceBar],
    start_date: date,
    end_date: date,
    step_bars: int,
    screener_config: ScreenerConfig,
    simulation_config: TradeSimulationConfig,
) -> tuple[list[date], list[WalkForwardResult], dict[str, list[PerformanceSummary]]]:
    all_bars = list(bars)
    as_of_dates = generate_as_of_dates(
        (bar.trading_date for bar in all_bars),
        start_date,
        end_date,
        step_bars,
    )
    if not as_of_dates:
        raise ValueError("指定期間内に基準日がありません")

    results = []
    executed_dates = []
    for as_of_date in as_of_dates:
        try:
            _, daily_results, _ = run_trade_simulation(
                all_bars,
                as_of_date,
                screener_config,
                simulation_config,
            )
        except ValueError as exc:
            if "十分な履歴" in str(exc):
                continue
            raise
        executed_dates.append(as_of_date)
        results.extend(WalkForwardResult(**asdict(item)) for item in daily_results)
    summaries = {
        "overall": [summarize_performance("全体", results)],
        "rank": summarize_grouped(results, lambda item: item.rank, ("A", "B", "C")),
        "atr": summarize_grouped(results, lambda item: _bucket(item.atr_pct, [(3, "<3%"), (5, "3-5%"), (float("inf"), ">=5%")])),
        "volume": summarize_grouped(results, lambda item: _bucket(item.volume_spike_ratio, [(1, "<1.0"), (1.5, "1.0-1.5"), (float("inf"), ">=1.5")])),
        "change_20d": summarize_grouped(results, lambda item: _bucket(item.change_20d_pct, [(-20, "<-20%"), (0, "-20-0%"), (10, "0-10%"), (float("inf"), ">=10%")])),
        "upside": summarize_grouped(results, lambda item: _bucket(item.upside_pct, [(15, "<15%"), (30, "15-30%"), (float("inf"), ">=30%")])),
        "code": summarize_grouped(results, lambda item: f"{item.tv_code} {item.name}"),
    }
    return executed_dates, results, summaries


def summarize_grouped(
    results: list[WalkForwardResult],
    key: Callable[[WalkForwardResult], str],
    ordered_groups: Iterable[str] | None = None,
) -> list[PerformanceSummary]:
    grouped: dict[str, list[WalkForwardResult]] = {}
    for result in results:
        grouped.setdefault(key(result), []).append(result)
    groups = list(ordered_groups) if ordered_groups is not None else sorted(grouped)
    return [summarize_performance(group, grouped[group]) for group in groups if group in grouped]


def summarize_performance(group: str, results: list[WalkForwardResult]) -> PerformanceSummary:
    entered = [item for item in results if item.entry_triggered]
    completed = [item for item in entered if item.evaluation_status == "完了"]
    returns = [item.trade_return_pct for item in completed if item.trade_return_pct is not None]
    return PerformanceSummary(
        group=group,
        candidates=len(results),
        entries=len(entered),
        completed_trades=len(completed),
        win_rate_pct=_rate(value > 0 for value in returns),
        avg_trade_return_pct=_average(returns),
        median_trade_return_pct=round(median(returns), 2) if returns else None,
        take_profit_rate_pct=_rate(item.exit_type == "take_profit" for item in completed),
        stop_loss_rate_pct=_rate(item.exit_type == "stop_loss" for item in completed),
        time_exit_rate_pct=_rate(item.exit_type == "time_exit" for item in completed),
        avg_holding_days=_average(item.holding_days for item in completed),
        max_drawdown_pct=min((item.max_drawdown_pct for item in completed if item.max_drawdown_pct is not None), default=None),
    )


def _bucket(value: float, bands: list[tuple[float, str]]) -> str:
    for upper_bound, label in bands:
        if value < upper_bound:
            return label
    return bands[-1][1]


def _average(values: Iterable[float | int | None]) -> float | None:
    available = [value for value in values if value is not None]
    return round(mean(available), 2) if available else None


def _rate(values: Iterable[bool]) -> float | None:
    items = list(values)
    return round(sum(items) / len(items) * 100, 2) if items else None


WALK_FORWARD_HEADERS = {
    "as_of_date": "基準日",
    "rank": "ランク",
    "score": "スコア",
    "code": "銘柄コード",
    "name": "銘柄名",
    "tv_code": "TradingViewコード",
    "atr_pct": "ATR%",
    "volume_spike_ratio": "出来高急増率",
    "change_20d_pct": "20日騰落率%",
    "upside_pct": "上昇余地%",
    "setup_high": "セットアップ日高値",
    "entry_triggered": "E強発生",
    "entry_date": "E強発生日",
    "entry_price": "仮想エントリー価格",
    "take_profit_price": "利確価格",
    "stop_loss_price": "損切り価格",
    "exit_type": "exit_type",
    "exit_date": "exit_date",
    "exit_price": "exit_price",
    "trade_return_pct": "trade_return_pct",
    "holding_days": "holding_days",
    "max_drawdown_pct": "最大DD%",
    "same_day_both_hit": "同日利確損切り到達",
    "evaluation_status": "評価状態",
}


def write_walk_forward_csv(path: Path, results: Iterable[WalkForwardResult]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    columns = [field.name for field in fields(WalkForwardResult)]
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writerow(WALK_FORWARD_HEADERS)
        for result in results:
            writer.writerow(asdict(result))


def write_walk_forward_report(
    path: Path,
    input_path: Path,
    start_date: date,
    end_date: date,
    step_bars: int,
    as_of_dates: list[date],
    summaries: dict[str, list[PerformanceSummary]],
    screener_config: ScreenerConfig,
    simulation_config: TradeSimulationConfig,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    overall = summaries["overall"][0]
    lines = [
        "# E強後戦略 ウォークフォワード検証レポート",
        "",
        "このレポートは自動売買の成績ではありません。複数基準日でE強後の決済ルールを検証した事後評価です。",
        "",
        f"- 入力CSV: `{input_path}`",
        f"- 指定期間: `{start_date.isoformat()}` 〜 `{end_date.isoformat()}`",
        f"- 実行基準日数: {len(as_of_dates)}",
        f"- 基準日間隔: {step_bars}営業日",
        f"- 利確: +{simulation_config.take_profit_pct:.2f}%",
        f"- 損切り: -{simulation_config.stop_loss_pct:.2f}%",
        f"- 保有期限: {simulation_config.holding_limit_bars}営業日",
        f"- E強待機期限: {simulation_config.entry_valid_bars}営業日",
        f"- スクリーナー必要上昇余地: {screener_config.required_upside_pct:.2f}%",
        f"- 同日利確・損切り到達時: `{simulation_config.same_day_policy}`優先",
        f"- 追加フィルタ: {_describe_filters(simulation_config)}",
        "- 未来参照防止: 各基準日の候補抽出とフィルタには、その基準日以前のOHLCVだけを使用",
        "",
        "## 全体集計",
        "",
    ]
    lines.extend(_summary_table([overall]))
    sections = [
        ("ランク別成績", "rank"),
        ("ATR%別成績", "atr"),
        ("出来高急増率別成績", "volume"),
        ("20日騰落率別成績", "change_20d"),
        ("上値余地別成績", "upside"),
        ("銘柄別成績", "code"),
    ]
    for title, key in sections:
        lines.extend(["", f"## {title}", ""])
        lines.extend(_summary_table(summaries[key]))
    lines.extend(
        [
            "",
            "## 注意事項",
            "",
            "- 同一銘柄が複数の基準日で候補になる場合、それぞれ独立した検証行として集計します。",
            "- 完了取引だけを損益、勝率、到達率、平均保有日数、最大DDの集計対象にします。",
            "- 日足OHLCVで同日に利確線と損切り線へ到達した場合、初期値は保守的に損切り優先です。",
            "- 手数料、税金、スリッページ、決算日、流動性は反映していません。",
            "- この機能は戦略検証用です。注文機能や自動売買機能ではありません。",
            "",
        ]
    )
    path.write_text("\n".join(lines), encoding="utf-8")


def _summary_table(summaries: list[PerformanceSummary]) -> list[str]:
    lines = [
        "|区分|候補数|E強発生数|完了取引数|勝率%|平均損益%|中央損益%|利確率%|損切り率%|タイムアウト率%|平均保有日数|最大DD%|",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for item in summaries:
        lines.append(
            f"|{item.group}|{item.candidates}|{item.entries}|{item.completed_trades}|"
            f"{_format_number(item.win_rate_pct)}|{_format_number(item.avg_trade_return_pct)}|"
            f"{_format_number(item.median_trade_return_pct)}|{_format_number(item.take_profit_rate_pct)}|"
            f"{_format_number(item.stop_loss_rate_pct)}|{_format_number(item.time_exit_rate_pct)}|"
            f"{_format_number(item.avg_holding_days)}|{_format_number(item.max_drawdown_pct)}|"
        )
    return lines


def _describe_filters(config: TradeSimulationConfig) -> str:
    filters = [f"ランク={','.join(config.ranks)}"]
    if config.min_atr_pct is not None:
        filters.append(f"ATR%>={config.min_atr_pct:.2f}")
    if config.max_atr_pct is not None:
        filters.append(f"ATR%<={config.max_atr_pct:.2f}")
    if config.min_volume_spike_ratio is not None:
        filters.append(f"出来高急増率>={config.min_volume_spike_ratio:.2f}")
    if config.change_20d_min_pct is not None:
        filters.append(f"20日騰落率>={config.change_20d_min_pct:.2f}%")
    if config.change_20d_max_pct is not None:
        filters.append(f"20日騰落率<={config.change_20d_max_pct:.2f}%")
    if config.min_upside_pct is not None:
        filters.append(f"上値余地>={config.min_upside_pct:.2f}%")
    if config.max_upside_pct is not None:
        filters.append(f"上値余地<={config.max_upside_pct:.2f}%")
    return ", ".join(filters)


def _format_number(value: float | None) -> str:
    return "-" if value is None else f"{value:.2f}"
