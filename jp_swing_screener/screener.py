from __future__ import annotations

import csv
import math
from dataclasses import dataclass, fields
from datetime import date
from pathlib import Path
from statistics import mean
from typing import Iterable


@dataclass(frozen=True)
class PriceBar:
    trading_date: date
    code: str
    name: str
    open: float
    high: float
    low: float
    close: float
    volume: int
    market: str = "TSE"

    @property
    def trading_value(self) -> float:
        return self.close * self.volume


@dataclass
class ScreenResult:
    rank: str
    score: float
    liquidity_score: float
    volatility_score: float
    volume_score: float
    pullback_score: float
    trend_score: float
    upside_score: float
    momentum_score: float
    penalty_score: float
    rank_reason: str
    selection_reason: str
    exclusion_reason: str
    code: str
    name: str
    close: float
    trading_value: float
    avg_trading_value_5d: float
    avg_trading_value_20d: float
    change_1d_pct: float
    change_5d_pct: float
    change_20d_pct: float
    volume_spike_ratio: float
    atr_pct: float
    pullback_5d_pct: float
    pullback_20d_pct: float
    ma25_deviation_pct: float
    ma75_deviation_pct: float
    new_high_flag: bool
    upside_pct: float
    pullback_judgement: str
    upside_judgement: str
    notes: str
    eligible: bool
    tv_code: str


@dataclass(frozen=True)
class ScreenerConfig:
    liquidity_universe_size: int = 100
    watchlist_size: int = 15
    min_history_bars: int = 76
    min_trading_value: float = 100_000_000
    min_avg_trading_value_20d: float = 50_000_000
    min_close: float = 100
    required_upside_pct: float = 10.0
    extreme_daily_gain_pct: float = 25.0
    extreme_5d_gain_pct: float = 40.0
    extreme_atr_pct: float = 18.0
    resistance_lookback: int = 60


REQUIRED_COLUMNS = {"date", "code", "name", "open", "high", "low", "close", "volume"}


def load_price_bars(path: Path) -> list[PriceBar]:
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        missing = REQUIRED_COLUMNS - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"CSVに必要な列がありません: {', '.join(sorted(missing))}")

        bars = []
        for line_number, row in enumerate(reader, start=2):
            try:
                bar = PriceBar(
                    trading_date=date.fromisoformat(row["date"]),
                    code=row["code"].strip(),
                    name=row["name"].strip(),
                    open=float(row["open"]),
                    high=float(row["high"]),
                    low=float(row["low"]),
                    close=float(row["close"]),
                    volume=int(float(row["volume"])),
                    market=(row.get("market") or "TSE").strip(),
                )
            except (TypeError, ValueError) as exc:
                raise ValueError(f"CSV {line_number}行目を読み込めません: {exc}") from exc
            if not bar.code or not bar.name:
                raise ValueError(f"CSV {line_number}行目のcodeまたはnameが空です")
            if min(bar.open, bar.high, bar.low, bar.close, bar.volume) <= 0:
                raise ValueError(f"CSV {line_number}行目のOHLCVは正の値にしてください")
            if bar.high < max(bar.open, bar.close) or bar.low > min(bar.open, bar.close):
                raise ValueError(f"CSV {line_number}行目の高値・安値がOHLCと矛盾しています")
            bars.append(bar)
    if not bars:
        raise ValueError("CSVに株価データがありません")
    return bars


def group_bars(bars: Iterable[PriceBar]) -> dict[str, list[PriceBar]]:
    grouped: dict[str, list[PriceBar]] = {}
    for bar in bars:
        grouped.setdefault(bar.code, []).append(bar)
    for code in grouped:
        grouped[code].sort(key=lambda item: item.trading_date)
    return grouped


def percent_change(current: float, previous: float) -> float:
    return (current / previous - 1) * 100


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(value, high))


def band_score(value: float, points: list[tuple[float, float]]) -> float:
    """Linearly interpolate a score from ascending (value, score) points."""
    if value <= points[0][0]:
        return points[0][1]
    for (left_value, left_score), (right_value, right_score) in zip(points, points[1:]):
        if value <= right_value:
            ratio = (value - left_value) / (right_value - left_value)
            return left_score + (right_score - left_score) * ratio
    return points[-1][1]


def average(values: Iterable[float]) -> float:
    items = list(values)
    return mean(items) if items else math.nan


def average_true_range(bars: list[PriceBar], length: int = 14) -> float:
    true_ranges = []
    for previous, current in zip(bars[-length - 1 : -1], bars[-length:]):
        true_ranges.append(
            max(
                current.high - current.low,
                abs(current.high - previous.close),
                abs(current.low - previous.close),
            )
        )
    return average(true_ranges)


def _score_result(result: ScreenResult) -> None:
    # Liquidity 20, volatility 20, volume expansion 15, pullback 15,
    # trend 15, upside 10, momentum 5.
    liquidity = band_score(
        result.avg_trading_value_20d / 100_000_000,
        [(0.5, 0), (1, 5), (5, 12), (20, 18), (50, 20)],
    )
    volatility = band_score(
        result.atr_pct,
        [(1, 0), (2, 5), (4, 14), (7, 20), (10, 17), (15, 7), (18, 0)],
    )
    volume = band_score(
        result.volume_spike_ratio,
        [(0.5, 0), (0.9, 3), (1.2, 9), (1.8, 15), (3, 12), (5, 5)],
    )
    pullback = band_score(
        result.pullback_20d_pct,
        [(0, 4), (3, 9), (7, 15), (12, 12), (18, 5), (25, 0)],
    )
    trend = band_score(
        result.ma75_deviation_pct,
        [(-25, 0), (-12, 3), (-5, 9), (0, 13), (10, 15), (25, 10), (40, 2)],
    )
    upside = band_score(
        result.upside_pct,
        [(0, 0), (5, 3), (10, 7), (20, 10), (35, 8), (60, 3)],
    )
    momentum = band_score(
        result.change_20d_pct,
        [(-30, 0), (-10, 1), (0, 3), (10, 5), (20, 4), (35, 1), (50, 0)],
    )
    penalty = 0.0
    if result.change_1d_pct > 12:
        penalty += min((result.change_1d_pct - 12) * 0.8, 10)
    if result.change_5d_pct > 25:
        penalty += min((result.change_5d_pct - 25) * 0.5, 10)
    if result.ma25_deviation_pct > 15:
        penalty += min((result.ma25_deviation_pct - 15) * 0.5, 8)
    result.liquidity_score = round(liquidity, 1)
    result.volatility_score = round(volatility, 1)
    result.volume_score = round(volume, 1)
    result.pullback_score = round(pullback, 1)
    result.trend_score = round(trend, 1)
    result.upside_score = round(upside, 1)
    result.momentum_score = round(momentum, 1)
    result.penalty_score = round(penalty, 1)
    result.score = round(clamp(liquidity + volatility + volume + pullback + trend + upside + momentum - penalty, 0, 100), 1)


def _rank_reason(rank: str, score: float) -> str:
    if rank == "A":
        return f"A: スコア{score:.1f}点。75点以上"
    if rank == "B":
        return f"B: スコア{score:.1f}点。60点以上75点未満"
    return f"C: スコア{score:.1f}点。60点未満"


def _selection_reason(result: ScreenResult) -> str:
    components = [
        ("流動性", result.liquidity_score, 15),
        ("値幅", result.volatility_score, 15),
        ("出来高", result.volume_score, 9),
        ("押し目", result.pullback_score, 10),
        ("トレンド", result.trend_score, 10),
        ("上値余地", result.upside_score, 7),
        ("モメンタム", result.momentum_score, 4),
    ]
    strengths = [label for label, score, threshold in components if score >= threshold]
    return "・".join(strengths) if strengths else "総合評価"


def _evaluate_stock(bars: list[PriceBar], config: ScreenerConfig) -> ScreenResult:
    latest = bars[-1]
    close = latest.close
    closes = [bar.close for bar in bars]
    volumes = [bar.volume for bar in bars]
    trading_values = [bar.trading_value for bar in bars]
    pullback_5d_pct = (max(bar.high for bar in bars[-5:]) - close) / close * 100
    pullback_20d_pct = (max(bar.high for bar in bars[-20:]) - close) / close * 100
    resistance_high = max(bar.high for bar in bars[-config.resistance_lookback - 1 : -1])
    upside_pct = (resistance_high - close) / close * 100
    atr_pct = average_true_range(bars) / close * 100
    volume_spike_ratio = latest.volume / average(volumes[-21:-1])
    new_high_flag = close > max(bar.high for bar in bars[-21:-1])
    notes = []
    eligible = True

    if latest.trading_value < config.min_trading_value:
        notes.append("前日売買代金が少ない")
        eligible = False
    if average(trading_values[-20:]) < config.min_avg_trading_value_20d:
        notes.append("20日平均売買代金が少ない")
        eligible = False
    if close < config.min_close:
        notes.append("低位株")
        eligible = False

    change_1d_pct = percent_change(close, closes[-2])
    change_5d_pct = percent_change(close, closes[-6])
    change_20d_pct = percent_change(close, closes[-21])
    ma25_deviation_pct = percent_change(close, average(closes[-25:]))
    ma75_deviation_pct = percent_change(close, average(closes[-75:]))

    if change_1d_pct > config.extreme_daily_gain_pct:
        notes.append("前日急騰")
        eligible = False
    if change_5d_pct > config.extreme_5d_gain_pct:
        notes.append("5日急騰")
        eligible = False
    if atr_pct > config.extreme_atr_pct:
        notes.append("ATR過大")
        eligible = False
    if ma75_deviation_pct < -20:
        notes.append("75日線を大幅に下回る")
        eligible = False
    if pullback_20d_pct > 25:
        notes.append("20日高値からの下落が深い")
        eligible = False
    if upside_pct < config.required_upside_pct:
        notes.append("上昇余地不足")
    if volume_spike_ratio > 4:
        notes.append("出来高急増に注意")

    result = ScreenResult(
        rank="",
        score=0,
        liquidity_score=0,
        volatility_score=0,
        volume_score=0,
        pullback_score=0,
        trend_score=0,
        upside_score=0,
        momentum_score=0,
        penalty_score=0,
        rank_reason="",
        selection_reason="",
        exclusion_reason="",
        code=latest.code,
        name=latest.name,
        close=close,
        trading_value=latest.trading_value,
        avg_trading_value_5d=average(trading_values[-5:]),
        avg_trading_value_20d=average(trading_values[-20:]),
        change_1d_pct=change_1d_pct,
        change_5d_pct=change_5d_pct,
        change_20d_pct=change_20d_pct,
        volume_spike_ratio=volume_spike_ratio,
        atr_pct=atr_pct,
        pullback_5d_pct=pullback_5d_pct,
        pullback_20d_pct=pullback_20d_pct,
        ma25_deviation_pct=ma25_deviation_pct,
        ma75_deviation_pct=ma75_deviation_pct,
        new_high_flag=new_high_flag,
        upside_pct=upside_pct,
        pullback_judgement=_pullback_judgement(pullback_20d_pct),
        upside_judgement="十分" if upside_pct >= config.required_upside_pct else "不足",
        notes="; ".join(notes) if notes else "-",
        eligible=eligible,
        tv_code=f"TSE:{latest.code}",
    )
    _score_result(result)
    result.rank = rank_for_score(result.score)
    result.rank_reason = _rank_reason(result.rank, result.score)
    result.selection_reason = _selection_reason(result)
    return result


def _pullback_judgement(pullback_pct: float) -> str:
    if 3 <= pullback_pct <= 12:
        return "適度"
    if pullback_pct < 3:
        return "高値圏"
    if pullback_pct <= 20:
        return "深め"
    return "下落注意"


def rank_for_score(score: float) -> str:
    if score >= 75:
        return "A"
    if score >= 60:
        return "B"
    return "C"


def screen_stocks(bars: Iterable[PriceBar], config: ScreenerConfig) -> tuple[list[ScreenResult], list[ScreenResult]]:
    grouped = group_bars(bars)
    history_ready = {
        code: items
        for code, items in grouped.items()
        if len(items) >= max(config.min_history_bars, config.resistance_lookback + 1)
    }
    if not history_ready:
        raise ValueError("十分な履歴を持つ銘柄がありません。各銘柄に76営業日以上のデータを用意してください")

    universe = sorted(history_ready.values(), key=lambda items: items[-1].trading_value, reverse=True)
    universe = universe[: config.liquidity_universe_size]
    results = sorted((_evaluate_stock(items, config) for items in universe), key=lambda item: item.score, reverse=True)
    watchlist = [
        result
        for result in results
        if result.eligible and result.upside_pct >= config.required_upside_pct
    ][: config.watchlist_size]
    watchlist_codes = {result.code for result in watchlist}
    for result in results:
        reasons = []
        passes_hard_filters = result.eligible
        if not passes_hard_filters:
            reasons.extend(note for note in result.notes.split("; ") if note != "上昇余地不足")
        if result.upside_pct < config.required_upside_pct:
            reasons.append(f"上昇余地{result.upside_pct:.2f}%: 必要な{config.required_upside_pct:.2f}%未満")
        if result.code not in watchlist_codes and not reasons:
            reasons.append(f"スコア順位が上位{config.watchlist_size}件外")
        result.eligible = passes_hard_filters and result.upside_pct >= config.required_upside_pct
        result.exclusion_reason = "; ".join(reasons) if reasons else "-"
    return results, watchlist


CSV_HEADERS = {
    "rank": "ランク",
    "score": "スコア",
    "liquidity_score": "liquidity_score",
    "volatility_score": "volatility_score",
    "volume_score": "volume_score",
    "pullback_score": "pullback_score",
    "trend_score": "trend_score",
    "upside_score": "upside_score",
    "momentum_score": "momentum_score",
    "penalty_score": "penalty_score",
    "rank_reason": "ランク理由",
    "selection_reason": "選定理由",
    "exclusion_reason": "除外理由",
    "code": "銘柄コード",
    "name": "銘柄名",
    "close": "終値",
    "trading_value": "売買代金",
    "avg_trading_value_5d": "5日平均売買代金",
    "avg_trading_value_20d": "20日平均売買代金",
    "change_1d_pct": "前日騰落率%",
    "change_5d_pct": "5日騰落率%",
    "change_20d_pct": "20日騰落率%",
    "volume_spike_ratio": "出来高急増率",
    "atr_pct": "ATR%",
    "pullback_5d_pct": "5日高値からの押し率%",
    "pullback_20d_pct": "20日高値からの押し率%",
    "ma25_deviation_pct": "25日線乖離率%",
    "ma75_deviation_pct": "75日線乖離率%",
    "new_high_flag": "直近高値更新フラグ",
    "upside_pct": "上昇余地%",
    "pullback_judgement": "押し目判定",
    "upside_judgement": "上昇余地判定",
    "notes": "注意点",
    "eligible": "ウォッチリスト候補",
    "tv_code": "TradingViewウォッチリスト用コード",
}
CSV_COLUMNS = [field.name for field in fields(ScreenResult)]


def write_csv(path: Path, results: Iterable[ScreenResult]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS)
        writer.writerow(CSV_HEADERS)
        for result in results:
            writer.writerow(result.__dict__)


def write_tv_watchlist(path: Path, watchlist: Iterable[ScreenResult]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(",".join(result.tv_code for result in watchlist) + "\n", encoding="utf-8")


def write_report(path: Path, results: list[ScreenResult], watchlist: list[ScreenResult], input_path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# 日本株スイング候補レポート",
        "",
        "このレポートは自動売買指示ではありません。TradingViewでE強相当のエントリー確認を待つための監視候補です。",
        "",
        f"- 入力CSV: `{input_path}`",
        f"- 売買代金上位の評価銘柄数: {len(results)}",
        f"- ウォッチリスト採用数: {len(watchlist)}",
        "- TradingViewコード形式: `TSE:銘柄コード`",
        "",
        "## ウォッチリスト",
        "",
        "|ランク|スコア|コード|銘柄名|終値|売買代金(億円)|ATR%|5日騰落率|20日騰落率|出来高急増率|押し目|上値余地%|注意点|",
        "|---|---:|---|---|---:|---:|---:|---:|---:|---:|---|---:|---|",
    ]
    for item in watchlist:
        lines.append(
            f"|{item.rank}|{item.score:.1f}|{item.tv_code}|{item.name}|{item.close:.2f}|"
            f"{item.trading_value / 100_000_000:.2f}|{item.atr_pct:.2f}|{item.change_5d_pct:.2f}|"
            f"{item.change_20d_pct:.2f}|{item.volume_spike_ratio:.2f}|{item.pullback_judgement}|"
            f"{item.upside_pct:.2f}|{item.notes}|"
        )
    lines.extend(
        [
            "",
            "## スコア内訳",
            "",
            "|ランク|コード|銘柄名|合計|流動性 /20|値幅 /20|出来高 /15|押し目 /15|トレンド /15|上値余地 /10|モメンタム /5|減点|ランク理由|選定理由|注意点|",
            "|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|---|",
        ]
    )
    for item in watchlist:
        lines.append(
            f"|{item.rank}|{item.tv_code}|{item.name}|{item.score:.1f}|{item.liquidity_score:.1f}|"
            f"{item.volatility_score:.1f}|{item.volume_score:.1f}|{item.pullback_score:.1f}|"
            f"{item.trend_score:.1f}|{item.upside_score:.1f}|{item.momentum_score:.1f}|"
            f"{item.penalty_score:.1f}|{item.rank_reason}|{item.selection_reason}|{item.notes}|"
        )
    excluded = [item for item in results if item.exclusion_reason != "-"]
    lines.extend(
        [
            "",
            "## 除外銘柄",
            "",
            "|ランク|スコア|コード|銘柄名|上値余地%|除外理由|注意点|",
            "|---|---:|---|---|---:|---|---|",
        ]
    )
    for item in excluded:
        lines.append(
            f"|{item.rank}|{item.score:.1f}|{item.tv_code}|{item.name}|{item.upside_pct:.2f}|"
            f"{item.exclusion_reason}|{item.notes}|"
        )
    lines.extend(
        [
            "",
            "## 確認事項",
            "",
            "- このツールは注文を発注しません。",
            "- 採用銘柄でも即時購入せず、TradingViewの日足確定後にE強相当のエントリー条件を確認してください。",
            "- 購入前に決算日、適時開示、業績、指数地合い、流動性、損切り幅を確認してください。",
            "- 目標利回りや許容ドローダウンは達成を保証しません。家庭用資金を投資へ回さないでください。",
            "",
        ]
    )
    path.write_text("\n".join(lines), encoding="utf-8")
