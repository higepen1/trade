from __future__ import annotations

import csv
from dataclasses import asdict, dataclass, fields
from datetime import date
from pathlib import Path
from statistics import mean
from typing import Iterable

from jp_swing_screener.screener import PriceBar, ScreenResult, ScreenerConfig, group_bars, screen_stocks


def parse_ranks(value: str) -> tuple[str, ...]:
    normalized = value.strip().upper()
    if normalized == "ALL":
        return ("A", "B", "C")
    ranks = tuple(dict.fromkeys(part.strip() for part in normalized.split(",") if part.strip()))
    invalid = [rank for rank in ranks if rank not in ("A", "B", "C")]
    if not ranks or invalid:
        raise ValueError("ランクはALL、A、B、C、またはA,Bのようなカンマ区切りで指定してください")
    return ranks


@dataclass(frozen=True)
class TradeSimulationConfig:
    entry_valid_bars: int = 20
    holding_limit_bars: int = 20
    take_profit_pct: float = 10.0
    stop_loss_pct: float = 8.0
    same_day_policy: str = "stop_loss"
    ranks: tuple[str, ...] = ("A", "B", "C")
    min_atr_pct: float | None = None
    max_atr_pct: float | None = None
    min_volume_spike_ratio: float | None = None
    change_20d_min_pct: float | None = None
    change_20d_max_pct: float | None = None
    min_upside_pct: float | None = None
    max_upside_pct: float | None = None


@dataclass
class TradeSimulationResult:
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


@dataclass
class TradeRankSummary:
    rank: str
    candidates: int
    entries: int
    completed_trades: int
    win_rate_pct: float | None
    avg_trade_return_pct: float | None
    avg_holding_days: float | None
    take_profit_rate_pct: float | None
    stop_loss_rate_pct: float | None
    time_exit_rate_pct: float | None
    max_drawdown_pct: float | None


def run_trade_simulation(
    bars: Iterable[PriceBar],
    as_of_date: date,
    screener_config: ScreenerConfig,
    simulation_config: TradeSimulationConfig,
) -> tuple[list[ScreenResult], list[TradeSimulationResult], list[TradeRankSummary]]:
    _validate_config(simulation_config)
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
    filtered = [candidate for candidate in watchlist if candidate_matches_filters(candidate, simulation_config)]
    results = [
        _simulate_candidate(candidate, grouped[candidate.code], as_of_date, simulation_config)
        for candidate in filtered
    ]
    return filtered, results, summarize_trades_by_rank(results)


def candidate_matches_filters(candidate: ScreenResult, config: TradeSimulationConfig) -> bool:
    if candidate.rank not in config.ranks:
        return False
    if config.min_atr_pct is not None and candidate.atr_pct < config.min_atr_pct:
        return False
    if config.max_atr_pct is not None and candidate.atr_pct > config.max_atr_pct:
        return False
    if config.min_volume_spike_ratio is not None and candidate.volume_spike_ratio < config.min_volume_spike_ratio:
        return False
    if config.change_20d_min_pct is not None and candidate.change_20d_pct < config.change_20d_min_pct:
        return False
    if config.change_20d_max_pct is not None and candidate.change_20d_pct > config.change_20d_max_pct:
        return False
    if config.min_upside_pct is not None and candidate.upside_pct < config.min_upside_pct:
        return False
    if config.max_upside_pct is not None and candidate.upside_pct > config.max_upside_pct:
        return False
    return True


def _validate_config(config: TradeSimulationConfig) -> None:
    if config.same_day_policy not in ("stop_loss", "take_profit"):
        raise ValueError("same_day_policyはstop_lossまたはtake_profitにしてください")
    if config.entry_valid_bars <= 0 or config.holding_limit_bars <= 0:
        raise ValueError("営業日数は1以上にしてください")
    if config.take_profit_pct <= 0 or config.stop_loss_pct <= 0:
        raise ValueError("利確率と損切り率は正の値にしてください")


def _simulate_candidate(
    candidate: ScreenResult,
    bars: list[PriceBar],
    as_of_date: date,
    config: TradeSimulationConfig,
) -> TradeSimulationResult:
    setup_bar = next(bar for bar in bars if bar.trading_date == as_of_date)
    future = [bar for bar in bars if bar.trading_date > as_of_date]
    search_window = future[: config.entry_valid_bars]
    entry_index = next((index for index, bar in enumerate(search_window) if bar.close > setup_bar.high), None)
    if entry_index is None:
        status = "未エントリー" if len(search_window) >= config.entry_valid_bars else f"E強判定データ不足: {len(search_window)}/{config.entry_valid_bars}営業日"
        return _empty_result(candidate, as_of_date, setup_bar.high, status)

    entry_bar = search_window[entry_index]
    entry_price = entry_bar.close
    take_profit_price = entry_price * (1 + config.take_profit_pct / 100)
    stop_loss_price = entry_price * (1 - config.stop_loss_pct / 100)
    after_entry = future[entry_index + 1 :]
    holding_window = after_entry[: config.holding_limit_bars]

    exit_type = ""
    exit_bar = None
    exit_price = None
    both_hit = False
    held_bars = []
    for index, bar in enumerate(holding_window):
        take_profit_hit = bar.high >= take_profit_price
        stop_loss_hit = bar.low <= stop_loss_price
        if not take_profit_hit and not stop_loss_hit:
            continue
        both_hit = take_profit_hit and stop_loss_hit
        exit_bar = bar
        held_bars = holding_window[: index + 1]
        if stop_loss_hit and (not take_profit_hit or config.same_day_policy == "stop_loss"):
            exit_type = "stop_loss"
            exit_price = stop_loss_price
        else:
            exit_type = "take_profit"
            exit_price = take_profit_price
        break
    if exit_bar is None:
        if len(holding_window) < config.holding_limit_bars:
            return _incomplete_result(
                candidate,
                as_of_date,
                setup_bar.high,
                entry_bar,
                take_profit_price,
                stop_loss_price,
                len(holding_window),
                config.holding_limit_bars,
            )
        exit_type = "time_exit"
        exit_bar = holding_window[-1]
        exit_price = exit_bar.close
        held_bars = holding_window

    return TradeSimulationResult(
        as_of_date=as_of_date.isoformat(),
        rank=candidate.rank,
        score=candidate.score,
        code=candidate.code,
        name=candidate.name,
        tv_code=candidate.tv_code,
        atr_pct=round(candidate.atr_pct, 2),
        volume_spike_ratio=round(candidate.volume_spike_ratio, 2),
        change_20d_pct=round(candidate.change_20d_pct, 2),
        upside_pct=round(candidate.upside_pct, 2),
        setup_high=setup_bar.high,
        entry_triggered=True,
        entry_date=entry_bar.trading_date.isoformat(),
        entry_price=round(entry_price, 2),
        take_profit_price=round(take_profit_price, 2),
        stop_loss_price=round(stop_loss_price, 2),
        exit_type=exit_type,
        exit_date=exit_bar.trading_date.isoformat(),
        exit_price=round(exit_price, 2),
        trade_return_pct=_percent_change(exit_price, entry_price),
        holding_days=len(held_bars),
        max_drawdown_pct=min(_percent_change(min(bar.low for bar in held_bars), entry_price), 0.0),
        same_day_both_hit=both_hit,
        evaluation_status="完了",
    )


def _empty_result(candidate: ScreenResult, as_of_date: date, setup_high: float, status: str) -> TradeSimulationResult:
    return TradeSimulationResult(
        as_of_date=as_of_date.isoformat(),
        rank=candidate.rank,
        score=candidate.score,
        code=candidate.code,
        name=candidate.name,
        tv_code=candidate.tv_code,
        atr_pct=round(candidate.atr_pct, 2),
        volume_spike_ratio=round(candidate.volume_spike_ratio, 2),
        change_20d_pct=round(candidate.change_20d_pct, 2),
        upside_pct=round(candidate.upside_pct, 2),
        setup_high=setup_high,
        entry_triggered=False,
        entry_date="",
        entry_price=None,
        take_profit_price=None,
        stop_loss_price=None,
        exit_type="not_entered",
        exit_date="",
        exit_price=None,
        trade_return_pct=None,
        holding_days=None,
        max_drawdown_pct=None,
        same_day_both_hit=False,
        evaluation_status=status,
    )


def _incomplete_result(
    candidate: ScreenResult,
    as_of_date: date,
    setup_high: float,
    entry_bar: PriceBar,
    take_profit_price: float,
    stop_loss_price: float,
    available: int,
    required: int,
) -> TradeSimulationResult:
    result = _empty_result(candidate, as_of_date, setup_high, f"エントリー後データ不足: {available}/{required}営業日")
    result.entry_triggered = True
    result.entry_date = entry_bar.trading_date.isoformat()
    result.entry_price = round(entry_bar.close, 2)
    result.take_profit_price = round(take_profit_price, 2)
    result.stop_loss_price = round(stop_loss_price, 2)
    result.exit_type = "insufficient_data"
    return result


def _percent_change(current: float, base: float) -> float:
    return round((current / base - 1) * 100, 2)


def summarize_trades_by_rank(results: list[TradeSimulationResult]) -> list[TradeRankSummary]:
    summaries = []
    for rank in ("A", "B", "C"):
        ranked = [result for result in results if result.rank == rank]
        if not ranked:
            continue
        entered = [result for result in ranked if result.entry_triggered]
        completed = [result for result in entered if result.evaluation_status == "完了"]
        summaries.append(
            TradeRankSummary(
                rank=rank,
                candidates=len(ranked),
                entries=len(entered),
                completed_trades=len(completed),
                win_rate_pct=_rate(result.trade_return_pct > 0 for result in completed if result.trade_return_pct is not None),
                avg_trade_return_pct=_average(result.trade_return_pct for result in completed),
                avg_holding_days=_average(result.holding_days for result in completed),
                take_profit_rate_pct=_rate(result.exit_type == "take_profit" for result in completed),
                stop_loss_rate_pct=_rate(result.exit_type == "stop_loss" for result in completed),
                time_exit_rate_pct=_rate(result.exit_type == "time_exit" for result in completed),
                max_drawdown_pct=min((result.max_drawdown_pct for result in completed if result.max_drawdown_pct is not None), default=None),
            )
        )
    return summaries


def _average(values: Iterable[float | int | None]) -> float | None:
    available = [value for value in values if value is not None]
    return round(mean(available), 2) if available else None


def _rate(values: Iterable[bool]) -> float | None:
    items = list(values)
    return round(sum(items) / len(items) * 100, 2) if items else None


TRADE_SIMULATION_HEADERS = {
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


def write_trade_simulation_csv(path: Path, results: Iterable[TradeSimulationResult]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    columns = [field.name for field in fields(TradeSimulationResult)]
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writerow(TRADE_SIMULATION_HEADERS)
        for result in results:
            writer.writerow(asdict(result))


def write_trade_simulation_report(
    path: Path,
    as_of_date: date,
    input_path: Path,
    results: list[TradeSimulationResult],
    summaries: list[TradeRankSummary],
    screener_config: ScreenerConfig,
    simulation_config: TradeSimulationConfig,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    completed = [result for result in results if result.evaluation_status == "完了"]
    lines = [
        "# E強後 利確・損切り先到達シミュレーション",
        "",
        "このレポートは自動売買の成績ではありません。E強相当条件後の決済ルールを検証するための事後評価です。",
        "",
        f"- 入力CSV: `{input_path}`",
        f"- 基準日: `{as_of_date.isoformat()}`",
        f"- フィルタ通過候補数: {len(results)}",
        f"- 完了取引数: {len(completed)}",
        f"- 利確: +{simulation_config.take_profit_pct:.2f}%",
        f"- 損切り: -{simulation_config.stop_loss_pct:.2f}%",
        f"- 保有期限: {simulation_config.holding_limit_bars}営業日",
        f"- E強待機期限: {simulation_config.entry_valid_bars}営業日",
        f"- 同日利確・損切り到達時: `{simulation_config.same_day_policy}`優先",
        f"- スクリーナー必要上昇余地: {screener_config.required_upside_pct:.2f}%",
        f"- 追加フィルタ: {_describe_filters(simulation_config)}",
        "- 未来参照防止: 候補スコアと追加フィルタは基準日以前のOHLCVだけで判定",
        "",
        "## ランク別集計",
        "",
        "|ランク|候補数|E強発生数|完了取引数|勝率%|平均損益%|平均保有日数|利確到達率%|損切り到達率%|タイムアウト率%|最大DD%|",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for summary in summaries:
        lines.append(
            f"|{summary.rank}|{summary.candidates}|{summary.entries}|{summary.completed_trades}|"
            f"{_format_number(summary.win_rate_pct)}|{_format_number(summary.avg_trade_return_pct)}|"
            f"{_format_number(summary.avg_holding_days)}|{_format_number(summary.take_profit_rate_pct)}|"
            f"{_format_number(summary.stop_loss_rate_pct)}|{_format_number(summary.time_exit_rate_pct)}|"
            f"{_format_number(summary.max_drawdown_pct)}|"
        )
    lines.extend(
        [
            "",
            "## 銘柄別結果",
            "",
            "|ランク|スコア|コード|銘柄名|ATR%|出来高急増率|20日騰落率%|上値余地%|E強日|エントリー|exit_type|exit_date|exit_price|損益%|保有日数|最大DD%|状態|",
            "|---|---:|---|---|---:|---:|---:|---:|---|---:|---|---|---:|---:|---:|---:|---|",
        ]
    )
    for result in results:
        lines.append(
            f"|{result.rank}|{result.score:.1f}|{result.tv_code}|{result.name}|{result.atr_pct:.2f}|"
            f"{result.volume_spike_ratio:.2f}|{result.change_20d_pct:.2f}|{result.upside_pct:.2f}|"
            f"{result.entry_date or '-'}|{_format_number(result.entry_price)}|{result.exit_type}|"
            f"{result.exit_date or '-'}|{_format_number(result.exit_price)}|{_format_number(result.trade_return_pct)}|"
            f"{_format_number(result.holding_days)}|{_format_number(result.max_drawdown_pct)}|{result.evaluation_status}|"
        )
    lines.extend(
        [
            "",
            "## 注意事項",
            "",
            "- 日足OHLCVでは、同じ日に利確線と損切り線へ到達した場合の先後を判定できません。初期値は保守的に損切り優先です。",
            "- E強発生日の終値で購入できたと仮定します。決済はその翌営業日以降で判定します。",
            "- 手数料、税金、スリッページ、決算日、流動性は反映していません。",
            "- この機能はルール検証用です。注文機能や自動売買機能ではありません。",
            "",
        ]
    )
    path.write_text("\n".join(lines), encoding="utf-8")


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


def _format_number(value: float | int | None) -> str:
    if value is None:
        return "-"
    if isinstance(value, int):
        return str(value)
    return f"{value:.2f}"
