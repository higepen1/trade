from __future__ import annotations

import csv
from dataclasses import asdict, dataclass, fields
from datetime import date
from pathlib import Path
from statistics import mean
from typing import Iterable

from jp_swing_screener.screener import PriceBar, ScreenResult, ScreenerConfig, group_bars, screen_stocks


@dataclass(frozen=True)
class EntryBacktestConfig:
    entry_valid_bars: int = 20
    atr_stop_multiplier: float = 2.0
    target_gain_pct: float = 10.0
    outcome_bars: int = 20


@dataclass
class EntryBacktestResult:
    as_of_date: str
    rank: str
    score: float
    code: str
    name: str
    tv_code: str
    setup_high: float
    setup_low: float
    entry_triggered: bool
    entry_date: str
    entry_wait_bars: int | None
    entry_price: float | None
    stop_price: float | None
    stop_risk_pct: float | None
    target_price: float | None
    evaluation_future_bars: int
    return_5d_pct: float | None
    return_10d_pct: float | None
    return_20d_pct: float | None
    max_upside_20d_pct: float | None
    max_drawdown_20d_pct: float | None
    hit_plus_10_pct: bool | None
    hit_plus_20_pct: bool | None
    hit_plus_30_pct: bool | None
    hit_minus_5_pct: bool | None
    hit_minus_10_pct: bool | None
    hit_minus_15_pct: bool | None
    evaluation_status: str


@dataclass
class EntryRankSummary:
    rank: str
    candidates: int
    entries: int
    entry_rate_pct: float
    completed_20d: int
    avg_return_5d_pct: float | None
    avg_return_10d_pct: float | None
    avg_return_20d_pct: float | None
    win_rate_20d_pct: float | None
    hit_plus_10_rate_pct: float | None
    max_drawdown_20d_pct: float | None


def run_entry_backtest(
    bars: Iterable[PriceBar],
    as_of_date: date,
    screener_config: ScreenerConfig,
    entry_config: EntryBacktestConfig,
) -> tuple[list[ScreenResult], list[EntryBacktestResult], list[EntryRankSummary]]:
    all_bars = list(bars)
    grouped = group_bars(all_bars)
    snapshot = [bar for bar in all_bars if bar.trading_date <= as_of_date]
    codes_on_as_of_date = {
        code
        for code, items in grouped.items()
        if any(bar.trading_date == as_of_date for bar in items)
    }
    snapshot = [bar for bar in snapshot if bar.code in codes_on_as_of_date]
    if not snapshot:
        raise ValueError(f"基準日 {as_of_date.isoformat()} の株価データがありません")

    _, watchlist = screen_stocks(snapshot, screener_config)
    outcomes = [
        _evaluate_entry(candidate, grouped[candidate.code], as_of_date, entry_config)
        for candidate in watchlist
    ]
    return watchlist, outcomes, summarize_entry_by_rank(outcomes)


def _evaluate_entry(
    candidate: ScreenResult,
    bars: list[PriceBar],
    as_of_date: date,
    config: EntryBacktestConfig,
) -> EntryBacktestResult:
    setup_bar = next(bar for bar in bars if bar.trading_date == as_of_date)
    future = [bar for bar in bars if bar.trading_date > as_of_date]
    entry_search_window = future[: config.entry_valid_bars]
    entry_index = next(
        (index for index, bar in enumerate(entry_search_window) if bar.close > setup_bar.high),
        None,
    )
    if entry_index is None:
        return _not_entered_result(candidate, as_of_date, setup_bar, len(entry_search_window), config.entry_valid_bars)

    entry_bar = entry_search_window[entry_index]
    entry_price = entry_bar.close
    atr_value = candidate.atr_pct / 100 * candidate.close
    stop_price = min(setup_bar.low, entry_price - atr_value * config.atr_stop_multiplier)
    target_price = entry_price * (1 + config.target_gain_pct / 100)
    after_entry = future[entry_index + 1 :]
    outcome_window = after_entry[: config.outcome_bars]
    max_upside = _percent_change(max(bar.high for bar in outcome_window), entry_price) if outcome_window else None
    max_drawdown = _percent_change(min(bar.low for bar in outcome_window), entry_price) if outcome_window else None
    available = len(outcome_window)

    return EntryBacktestResult(
        as_of_date=as_of_date.isoformat(),
        rank=candidate.rank,
        score=candidate.score,
        code=candidate.code,
        name=candidate.name,
        tv_code=candidate.tv_code,
        setup_high=setup_bar.high,
        setup_low=setup_bar.low,
        entry_triggered=True,
        entry_date=entry_bar.trading_date.isoformat(),
        entry_wait_bars=entry_index + 1,
        entry_price=entry_price,
        stop_price=round(stop_price, 2),
        stop_risk_pct=round((entry_price - stop_price) / entry_price * 100, 2),
        target_price=round(target_price, 2),
        evaluation_future_bars=available,
        return_5d_pct=_return_after(after_entry, entry_price, 5),
        return_10d_pct=_return_after(after_entry, entry_price, 10),
        return_20d_pct=_return_after(after_entry, entry_price, config.outcome_bars),
        max_upside_20d_pct=max_upside,
        max_drawdown_20d_pct=max_drawdown,
        hit_plus_10_pct=_hit_threshold(max_upside, 10),
        hit_plus_20_pct=_hit_threshold(max_upside, 20),
        hit_plus_30_pct=_hit_threshold(max_upside, 30),
        hit_minus_5_pct=_hit_threshold(max_drawdown, -5, lower=True),
        hit_minus_10_pct=_hit_threshold(max_drawdown, -10, lower=True),
        hit_minus_15_pct=_hit_threshold(max_drawdown, -15, lower=True),
        evaluation_status="完了" if available >= config.outcome_bars else f"エントリー後データ不足: {available}/{config.outcome_bars}営業日",
    )


def _not_entered_result(
    candidate: ScreenResult,
    as_of_date: date,
    setup_bar: PriceBar,
    searched_bars: int,
    entry_valid_bars: int,
) -> EntryBacktestResult:
    status = "未エントリー" if searched_bars >= entry_valid_bars else f"E強判定データ不足: {searched_bars}/{entry_valid_bars}営業日"
    return EntryBacktestResult(
        as_of_date=as_of_date.isoformat(),
        rank=candidate.rank,
        score=candidate.score,
        code=candidate.code,
        name=candidate.name,
        tv_code=candidate.tv_code,
        setup_high=setup_bar.high,
        setup_low=setup_bar.low,
        entry_triggered=False,
        entry_date="",
        entry_wait_bars=None,
        entry_price=None,
        stop_price=None,
        stop_risk_pct=None,
        target_price=None,
        evaluation_future_bars=0,
        return_5d_pct=None,
        return_10d_pct=None,
        return_20d_pct=None,
        max_upside_20d_pct=None,
        max_drawdown_20d_pct=None,
        hit_plus_10_pct=None,
        hit_plus_20_pct=None,
        hit_plus_30_pct=None,
        hit_minus_5_pct=None,
        hit_minus_10_pct=None,
        hit_minus_15_pct=None,
        evaluation_status=status,
    )


def _return_after(future: list[PriceBar], base: float, bars: int) -> float | None:
    if len(future) < bars:
        return None
    return _percent_change(future[bars - 1].close, base)


def _percent_change(current: float, base: float) -> float:
    return round((current / base - 1) * 100, 2)


def _hit_threshold(value: float | None, threshold: float, *, lower: bool = False) -> bool | None:
    if value is None:
        return None
    return value <= threshold if lower else value >= threshold


def summarize_entry_by_rank(results: list[EntryBacktestResult]) -> list[EntryRankSummary]:
    summaries = []
    for rank in ("A", "B", "C"):
        ranked = [result for result in results if result.rank == rank]
        if not ranked:
            continue
        entered = [result for result in ranked if result.entry_triggered]
        completed = [result for result in entered if result.return_20d_pct is not None]
        summaries.append(
            EntryRankSummary(
                rank=rank,
                candidates=len(ranked),
                entries=len(entered),
                entry_rate_pct=round(len(entered) / len(ranked) * 100, 2),
                completed_20d=len(completed),
                avg_return_5d_pct=_average_available(result.return_5d_pct for result in entered),
                avg_return_10d_pct=_average_available(result.return_10d_pct for result in entered),
                avg_return_20d_pct=_average_available(result.return_20d_pct for result in entered),
                win_rate_20d_pct=_rate(result.return_20d_pct > 0 for result in completed),
                hit_plus_10_rate_pct=_rate(result.hit_plus_10_pct is True for result in completed),
                max_drawdown_20d_pct=min(
                    (result.max_drawdown_20d_pct for result in completed if result.max_drawdown_20d_pct is not None),
                    default=None,
                ),
            )
        )
    return summaries


def _average_available(values: Iterable[float | None]) -> float | None:
    available = [value for value in values if value is not None]
    return round(mean(available), 2) if available else None


def _rate(values: Iterable[bool]) -> float | None:
    items = list(values)
    return round(sum(items) / len(items) * 100, 2) if items else None


ENTRY_BACKTEST_HEADERS = {
    "as_of_date": "基準日",
    "rank": "ランク",
    "score": "スコア",
    "code": "銘柄コード",
    "name": "銘柄名",
    "tv_code": "TradingViewコード",
    "setup_high": "セットアップ日高値",
    "setup_low": "セットアップ日安値",
    "entry_triggered": "E強発生",
    "entry_date": "E強発生日",
    "entry_wait_bars": "E強までの営業日数",
    "entry_price": "仮想エントリー価格",
    "stop_price": "損切り目安",
    "stop_risk_pct": "損切り幅%",
    "target_price": "利確目安",
    "evaluation_future_bars": "エントリー後評価可能営業日数",
    "return_5d_pct": "E強後5営業日リターン%",
    "return_10d_pct": "E強後10営業日リターン%",
    "return_20d_pct": "E強後20営業日リターン%",
    "max_upside_20d_pct": "E強後最大上昇率%",
    "max_drawdown_20d_pct": "E強後最大下落率%",
    "hit_plus_10_pct": "+10%到達",
    "hit_plus_20_pct": "+20%到達",
    "hit_plus_30_pct": "+30%到達",
    "hit_minus_5_pct": "-5%到達",
    "hit_minus_10_pct": "-10%到達",
    "hit_minus_15_pct": "-15%到達",
    "evaluation_status": "評価状態",
}


def write_entry_backtest_csv(path: Path, results: Iterable[EntryBacktestResult]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    columns = [field.name for field in fields(EntryBacktestResult)]
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writerow(ENTRY_BACKTEST_HEADERS)
        for result in results:
            writer.writerow(asdict(result))


def write_entry_backtest_report(
    path: Path,
    as_of_date: date,
    input_path: Path,
    results: list[EntryBacktestResult],
    summaries: list[EntryRankSummary],
    screener_config: ScreenerConfig,
    entry_config: EntryBacktestConfig,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    entries = sum(result.entry_triggered for result in results)
    completed = sum(result.return_20d_pct is not None for result in results)
    lines = [
        "# E強相当条件 エントリーバックテストレポート",
        "",
        "このレポートは自動売買の成績ではありません。スクリーナー候補でE強相当条件を待った場合の事後検証です。",
        "",
        f"- 入力CSV: `{input_path}`",
        f"- 基準日: `{as_of_date.isoformat()}`",
        f"- 候補銘柄数: {len(results)}",
        f"- E強発生数: {entries}",
        f"- E強後20営業日評価完了数: {completed}",
        f"- 必要上昇余地: {screener_config.required_upside_pct:.2f}%",
        f"- E強待機期限: {entry_config.entry_valid_bars}営業日",
        f"- 損切り目安: セットアップ日安値とE強終値から{entry_config.atr_stop_multiplier:.2f}ATR下のうち遠い方",
        f"- 利確目安: E強終値から+{entry_config.target_gain_pct:.2f}%",
        "- 未来参照防止: 候補スコアは基準日以前のOHLCVだけで計算",
        "",
        "## ランク別集計",
        "",
        "|ランク|候補数|E強発生数|E強発生率%|20日評価完了|平均5日%|平均10日%|平均20日%|20日勝率%|+10%到達率%|最大DD%|",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for summary in summaries:
        lines.append(
            f"|{summary.rank}|{summary.candidates}|{summary.entries}|{summary.entry_rate_pct:.2f}|"
            f"{summary.completed_20d}|{_format_number(summary.avg_return_5d_pct)}|"
            f"{_format_number(summary.avg_return_10d_pct)}|{_format_number(summary.avg_return_20d_pct)}|"
            f"{_format_number(summary.win_rate_20d_pct)}|{_format_number(summary.hit_plus_10_rate_pct)}|"
            f"{_format_number(summary.max_drawdown_20d_pct)}|"
        )
    lines.extend(
        [
            "",
            "## 候補別結果",
            "",
            "|ランク|スコア|コード|銘柄名|セットアップ高値|E強|E強発生日|待機日数|エントリー価格|損切り目安|利確目安|5日%|10日%|20日%|最大上昇%|最大下落%|+10%|+20%|+30%|-5%|-10%|-15%|評価状態|",
            "|---|---:|---|---|---:|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|---|---|---|---|---|",
        ]
    )
    for result in results:
        lines.append(
            f"|{result.rank}|{result.score:.1f}|{result.tv_code}|{result.name}|{result.setup_high:.2f}|"
            f"{_format_bool(result.entry_triggered)}|{result.entry_date or '-'}|{_format_number(result.entry_wait_bars)}|"
            f"{_format_number(result.entry_price)}|{_format_number(result.stop_price)}|{_format_number(result.target_price)}|"
            f"{_format_number(result.return_5d_pct)}|{_format_number(result.return_10d_pct)}|"
            f"{_format_number(result.return_20d_pct)}|{_format_number(result.max_upside_20d_pct)}|"
            f"{_format_number(result.max_drawdown_20d_pct)}|{_format_bool(result.hit_plus_10_pct)}|"
            f"{_format_bool(result.hit_plus_20_pct)}|{_format_bool(result.hit_plus_30_pct)}|"
            f"{_format_bool(result.hit_minus_5_pct)}|{_format_bool(result.hit_minus_10_pct)}|"
            f"{_format_bool(result.hit_minus_15_pct)}|{result.evaluation_status}|"
        )
    lines.extend(
        [
            "",
            "## 注意事項",
            "",
            "- E弱は使用しません。セットアップ日後に日足終値がセットアップ日高値を上回った場合だけE強相当と判定します。",
            "- E強判定には基準日後20営業日を使います。E強が出なかった候補は未エントリーです。",
            "- E強発生日の終値で購入できたと仮定します。手数料、税金、スリッページ、決算日、流動性は反映していません。",
            "- E強後リターンはE強発生日の翌営業日から数えます。",
            "",
        ]
    )
    path.write_text("\n".join(lines), encoding="utf-8")


def _format_number(value: float | int | None) -> str:
    if value is None:
        return "-"
    if isinstance(value, int):
        return str(value)
    return f"{value:.2f}"


def _format_bool(value: bool | None) -> str:
    if value is None:
        return "-"
    return "Yes" if value else "No"
