from __future__ import annotations

import csv
from dataclasses import asdict, dataclass, fields
from datetime import date
from pathlib import Path
from statistics import mean
from typing import Iterable

from jp_swing_screener.screener import PriceBar, ScreenResult, ScreenerConfig, group_bars, screen_stocks


@dataclass
class BacktestResult:
    as_of_date: str
    rank: str
    score: float
    code: str
    name: str
    tv_code: str
    base_close: float
    liquidity_score: float
    volatility_score: float
    volume_score: float
    pullback_score: float
    trend_score: float
    upside_score: float
    momentum_score: float
    penalty_score: float
    selection_reason: str
    future_bars: int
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
class RankSummary:
    rank: str
    candidates: int
    completed_20d: int
    avg_return_5d_pct: float | None
    avg_return_10d_pct: float | None
    avg_return_20d_pct: float | None
    win_rate_20d_pct: float | None
    hit_plus_10_rate_pct: float | None
    max_drawdown_20d_pct: float | None


def run_backtest(
    bars: Iterable[PriceBar],
    as_of_date: date,
    config: ScreenerConfig,
) -> tuple[list[ScreenResult], list[BacktestResult], list[RankSummary]]:
    all_bars = list(bars)
    grouped = group_bars(all_bars)
    snapshot = [
        bar
        for bar in all_bars
        if bar.trading_date <= as_of_date
    ]
    codes_on_as_of_date = {
        code
        for code, items in grouped.items()
        if any(bar.trading_date == as_of_date for bar in items)
    }
    snapshot = [bar for bar in snapshot if bar.code in codes_on_as_of_date]
    if not snapshot:
        raise ValueError(f"基準日 {as_of_date.isoformat()} の株価データがありません")

    _, watchlist = screen_stocks(snapshot, config)
    outcomes = [
        _evaluate_future(candidate, grouped[candidate.code], as_of_date)
        for candidate in watchlist
    ]
    summaries = summarize_by_rank(outcomes)
    return watchlist, outcomes, summaries


def _evaluate_future(candidate: ScreenResult, bars: list[PriceBar], as_of_date: date) -> BacktestResult:
    future = [bar for bar in bars if bar.trading_date > as_of_date]
    window = future[:20]
    base_close = candidate.close
    max_upside = _percent_change(max(bar.high for bar in window), base_close) if window else None
    max_drawdown = _percent_change(min(bar.low for bar in window), base_close) if window else None
    future_bars = len(window)

    return BacktestResult(
        as_of_date=as_of_date.isoformat(),
        rank=candidate.rank,
        score=candidate.score,
        code=candidate.code,
        name=candidate.name,
        tv_code=candidate.tv_code,
        base_close=base_close,
        liquidity_score=candidate.liquidity_score,
        volatility_score=candidate.volatility_score,
        volume_score=candidate.volume_score,
        pullback_score=candidate.pullback_score,
        trend_score=candidate.trend_score,
        upside_score=candidate.upside_score,
        momentum_score=candidate.momentum_score,
        penalty_score=candidate.penalty_score,
        selection_reason=candidate.selection_reason,
        future_bars=future_bars,
        return_5d_pct=_return_after(future, base_close, 5),
        return_10d_pct=_return_after(future, base_close, 10),
        return_20d_pct=_return_after(future, base_close, 20),
        max_upside_20d_pct=max_upside,
        max_drawdown_20d_pct=max_drawdown,
        hit_plus_10_pct=_hit_threshold(max_upside, 10),
        hit_plus_20_pct=_hit_threshold(max_upside, 20),
        hit_plus_30_pct=_hit_threshold(max_upside, 30),
        hit_minus_5_pct=_hit_threshold(max_drawdown, -5, lower=True),
        hit_minus_10_pct=_hit_threshold(max_drawdown, -10, lower=True),
        hit_minus_15_pct=_hit_threshold(max_drawdown, -15, lower=True),
        evaluation_status="完了" if future_bars >= 20 else f"将来データ不足: {future_bars}/20営業日",
    )


def _return_after(future: list[PriceBar], base_close: float, bars: int) -> float | None:
    if len(future) < bars:
        return None
    return _percent_change(future[bars - 1].close, base_close)


def _percent_change(current: float, base: float) -> float:
    return round((current / base - 1) * 100, 2)


def _hit_threshold(value: float | None, threshold: float, *, lower: bool = False) -> bool | None:
    if value is None:
        return None
    return value <= threshold if lower else value >= threshold


def summarize_by_rank(results: list[BacktestResult]) -> list[RankSummary]:
    summaries = []
    for rank in ("A", "B", "C"):
        ranked = [result for result in results if result.rank == rank]
        if not ranked:
            continue
        completed = [result for result in ranked if result.return_20d_pct is not None]
        summaries.append(
            RankSummary(
                rank=rank,
                candidates=len(ranked),
                completed_20d=len(completed),
                avg_return_5d_pct=_average_available(result.return_5d_pct for result in ranked),
                avg_return_10d_pct=_average_available(result.return_10d_pct for result in ranked),
                avg_return_20d_pct=_average_available(result.return_20d_pct for result in ranked),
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


BACKTEST_HEADERS = {
    "as_of_date": "基準日",
    "rank": "ランク",
    "score": "スコア",
    "code": "銘柄コード",
    "name": "銘柄名",
    "tv_code": "TradingViewコード",
    "base_close": "基準日終値",
    "liquidity_score": "liquidity_score",
    "volatility_score": "volatility_score",
    "volume_score": "volume_score",
    "pullback_score": "pullback_score",
    "trend_score": "trend_score",
    "upside_score": "upside_score",
    "momentum_score": "momentum_score",
    "penalty_score": "penalty_score",
    "selection_reason": "選定理由",
    "future_bars": "評価可能な将来営業日数",
    "return_5d_pct": "5営業日後リターン%",
    "return_10d_pct": "10営業日後リターン%",
    "return_20d_pct": "20営業日後リターン%",
    "max_upside_20d_pct": "期間中最大上昇率%",
    "max_drawdown_20d_pct": "期間中最大下落率%",
    "hit_plus_10_pct": "+10%到達",
    "hit_plus_20_pct": "+20%到達",
    "hit_plus_30_pct": "+30%到達",
    "hit_minus_5_pct": "-5%到達",
    "hit_minus_10_pct": "-10%到達",
    "hit_minus_15_pct": "-15%到達",
    "evaluation_status": "評価状態",
}


def write_backtest_csv(path: Path, results: Iterable[BacktestResult]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    columns = [field.name for field in fields(BacktestResult)]
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writerow(BACKTEST_HEADERS)
        for result in results:
            writer.writerow(asdict(result))


def write_backtest_report(
    path: Path,
    as_of_date: date,
    input_path: Path,
    results: list[BacktestResult],
    summaries: list[RankSummary],
    config: ScreenerConfig,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    completed = sum(result.return_20d_pct is not None for result in results)
    lines = [
        "# スクリーニング精度 バックテストレポート",
        "",
        "このレポートは自動売買の成績ではありません。基準日時点で作成したウォッチリスト候補の事後検証です。",
        "",
        f"- 入力CSV: `{input_path}`",
        f"- 基準日: `{as_of_date.isoformat()}`",
        f"- 候補銘柄数: {len(results)}",
        f"- 20営業日評価完了数: {completed}",
        f"- 必要上昇余地: {config.required_upside_pct:.2f}%",
        f"- ウォッチリスト上限: {config.watchlist_size}銘柄",
        "- 未来参照防止: スクリーニングには基準日以前のOHLCVだけを使用",
        "- 勝率: 20営業日後リターンがプラスの銘柄比率",
        "- 最大DD: 基準日終値から、その後20営業日中の最安値までの最大下落率",
        "",
        "## ランク別集計",
        "",
        "|ランク|候補数|20日評価完了|平均5日リターン%|平均10日リターン%|平均20日リターン%|20日勝率%|+10%到達率%|最大DD%|",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for summary in summaries:
        lines.append(
            f"|{summary.rank}|{summary.candidates}|{summary.completed_20d}|"
            f"{_format_number(summary.avg_return_5d_pct)}|{_format_number(summary.avg_return_10d_pct)}|"
            f"{_format_number(summary.avg_return_20d_pct)}|{_format_number(summary.win_rate_20d_pct)}|"
            f"{_format_number(summary.hit_plus_10_rate_pct)}|{_format_number(summary.max_drawdown_20d_pct)}|"
        )
    lines.extend(
        [
            "",
            "## 候補別結果",
            "",
            "|ランク|スコア|コード|銘柄名|基準日終値|5日%|10日%|20日%|最大上昇%|最大下落%|+10%|+20%|+30%|-5%|-10%|-15%|評価状態|",
            "|---|---:|---|---|---:|---:|---:|---:|---:|---:|---|---|---|---|---|---|---|",
        ]
    )
    for result in results:
        lines.append(
            f"|{result.rank}|{result.score:.1f}|{result.tv_code}|{result.name}|{result.base_close:.2f}|"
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
            "- 候補抽出の精度確認用です。注文機能や自動売買ロジックではありません。",
            "- 基準日終値で購入できたと仮定した単純評価です。TradingViewのE強発生日、約定価格、手数料、税金、スリッページは反映していません。",
            "- 20営業日未満の将来データしかない候補はCSVへ残しますが、20日集計から除外します。",
            "",
        ]
    )
    path.write_text("\n".join(lines), encoding="utf-8")


def _format_number(value: float | None) -> str:
    return "-" if value is None else f"{value:.2f}"


def _format_bool(value: bool | None) -> str:
    if value is None:
        return "-"
    return "Yes" if value else "No"
