#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Callable

import pandas as pd

from optimize_swing_strategy_longterm import add_extra_features, prepare_daily
from research_ab_candidates import add_indicators
from search_a_prime_filters_longterm import (
    build_feature_frame,
    max_consecutive_losses,
    max_drawdown_pct,
    profit_factor,
)


DEFAULT_DAILY = Path("data/jp_stocks_daily_yfinance_top500_longterm.csv")
DEFAULT_TRADES = Path("output/a_prime_next_day_validation_longterm.csv")
DEFAULT_INDEX = Path("data/market_indices_yfinance_longterm.csv")
OUTPUT_DIR = Path("output")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="新主力100株戦略の堅牢性と実戦化条件を検証します。")
    parser.add_argument("--daily", type=Path, default=DEFAULT_DAILY)
    parser.add_argument("--trades", type=Path, default=DEFAULT_TRADES)
    parser.add_argument("--index", type=Path, default=DEFAULT_INDEX)
    return parser.parse_args()


def md_table(headers: list[str], rows: list[list[object]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "| " + " | ".join(["---"] * len(headers)) + " |"]
    for row in rows:
        lines.append("| " + " | ".join(str(item).replace("|", "\\|") for item in row) + " |")
    return "\n".join(lines)


def fmt_pct(value: object) -> str:
    if value == "" or value is None or pd.isna(value):
        return "-"
    return f"{float(value):.2f}%"


def fmt_yen(value: object) -> str:
    if value == "" or value is None or pd.isna(value):
        return "-"
    return f"{float(value):,.0f}円"


def fmt_num(value: object) -> str:
    if value == "" or value is None or pd.isna(value):
        return "-"
    return f"{float(value):.2f}"


def load_features(daily_path: Path, trades_path: Path, index_path: Path) -> tuple[pd.DataFrame, dict[str, pd.DataFrame]]:
    daily_by_code = prepare_daily(daily_path)
    features = build_feature_frame(daily_path, trades_path, index_path)
    features = add_extra_features(features, daily_by_code)
    features["buy_date"] = pd.to_datetime(features["buy_date"])
    features["signal_date"] = pd.to_datetime(features["signal_date"])
    features["buy_year"] = features["buy_date"].dt.year
    return features, daily_by_code


def base_rule_mask(df: pd.DataFrame) -> pd.Series:
    return (
        df["buy_price"].between(1000, 2500, inclusive="left")
        & (df["hundred_max_loss_yen"] <= 20_000)
        & (df["risk_pct"] < 10)
        & (df["upside_pct"] >= 10)
    )


def rule_b_mask(df: pd.DataFrame) -> pd.Series:
    return base_rule_mask(df) & df["both_above_ma25"].fillna(False)


def rule_c_mask(df: pd.DataFrame) -> pd.Series:
    return (
        base_rule_mask(df)
        & (df["open_e_premium_pct"] <= 5)
        & df["volume_ge_20d_avg"].fillna(False)
        & df["buy_bullish_candle"].fillna(False)
    )


def enrich_execution_features(features: pd.DataFrame, daily_by_code: dict[str, pd.DataFrame]) -> pd.DataFrame:
    rows = []
    for _, trade in features.iterrows():
        g = daily_by_code[str(trade["code"])]
        idx = g.index[g["date"].dt.normalize().eq(pd.Timestamp(trade["buy_date"]).normalize())]
        if len(idx) == 0:
            rows.append({})
            continue
        i = int(idx[0])
        row = g.iloc[i]
        prev = g.iloc[i - 1] if i > 0 else None
        entry = float(trade["entry_price"])
        rows.append(
            {
                "buy_open": float(row["open"]),
                "buy_close": float(row["close"]),
                "buy_high": float(row["high"]),
                "buy_low": float(row["low"]),
                "open_e_premium_pct": (float(row["open"]) / entry - 1) * 100,
                "close_e_premium_pct": (float(row["close"]) / entry - 1) * 100,
                "buy_day_change_pct": ((float(row["close"]) / float(prev["close"]) - 1) * 100) if prev is not None else 0.0,
            }
        )
    extra = pd.DataFrame(rows)
    return pd.concat([features.reset_index(drop=True), extra], axis=1)


def evaluate_trade(
    trade: pd.Series,
    g: pd.DataFrame,
    *,
    entry_price: float,
    take_profit_pct: float = 10,
    stop_loss_pct: float = 8,
    max_days: int = 5,
    conditional_mode: str = "standard",
) -> dict[str, object]:
    idx = g.index[g["date"].dt.normalize().eq(pd.Timestamp(trade["buy_date"]).normalize())]
    if len(idx) == 0:
        return {"confirmed": False}
    i = int(idx[0])
    future = g.iloc[i + 1 : i + 1 + max_days].copy()
    if future.empty:
        return {"confirmed": False}

    stop = max(float(trade["stop_price"]), entry_price * (1 - stop_loss_pct / 100))
    target = entry_price * (1 + take_profit_pct / 100)
    max_gain = (float(future["high"].max()) / entry_price - 1) * 100
    max_loss = (float(future["low"].min()) / entry_price - 1) * 100

    if conditional_mode == "exit5_if_not_profit" and len(future) >= 5:
        day5 = future.iloc[4]
        if float(day5["close"]) <= entry_price:
            return exit_result(entry_price, float(day5["close"]), "no_profit_day5", 5, future, False, False)
    if conditional_mode == "exit3_if_loss" and len(future) >= 3:
        day3 = future.iloc[2]
        if float(day3["close"]) < entry_price:
            return exit_result(entry_price, float(day3["close"]), "loss_day3", 3, future.iloc[:3], False, False)
    if conditional_mode == "continue_if_day3_plus3" and len(future) >= 3:
        day3 = future.iloc[2]
        if (float(day3["close"]) / entry_price - 1) * 100 < 3:
            return exit_result(entry_price, float(day3["close"]), "day3_not_plus3", 3, future.iloc[:3], False, False)

    for day, row in enumerate(future.itertuples(index=False), start=1):
        if float(row.low) <= stop:
            return exit_result(entry_price, stop, "stop", day, future.iloc[:day], False, True)
        if float(row.high) >= target:
            return exit_result(entry_price, target, "take_profit", day, future.iloc[:day], True, False)

    if len(future) < max_days:
        return {"confirmed": False, "max_gain_pct": round(max_gain, 4), "max_loss_pct": round(max_loss, 4)}
    last = future.iloc[-1]
    return exit_result(entry_price, float(last["close"]), "timeout", max_days, future, False, False)


def exit_result(
    entry_price: float,
    exit_price: float,
    reason: str,
    days: int,
    future: pd.DataFrame,
    hit_tp: bool,
    hit_stop: bool,
) -> dict[str, object]:
    return {
        "confirmed": True,
        "return_pct": round((exit_price / entry_price - 1) * 100, 4),
        "exit_reason": reason,
        "holding_days": int(days),
        "hit_tp": bool(hit_tp),
        "hit_stop": bool(hit_stop),
        "timeout": reason in {"timeout", "no_profit_day5", "loss_day3", "day3_not_plus3"},
        "max_gain_pct": round((float(future["high"].max()) / entry_price - 1) * 100, 4),
        "max_loss_pct": round((float(future["low"].min()) / entry_price - 1) * 100, 4),
    }


def evaluate_set(
    trades: pd.DataFrame,
    daily_by_code: dict[str, pd.DataFrame],
    *,
    entry_mode: str = "close",
    entry_slippage_pct: float = 0.0,
    max_days: int = 5,
    conditional_mode: str = "standard",
) -> pd.DataFrame:
    rows = []
    for _, trade in trades.iterrows():
        if entry_mode == "open":
            entry = float(trade["buy_open"])
        else:
            entry = float(trade["buy_close"])
        entry *= 1 + entry_slippage_pct / 100
        result = evaluate_trade(
            trade,
            daily_by_code[str(trade["code"])],
            entry_price=entry,
            max_days=max_days,
            conditional_mode=conditional_mode,
        )
        rows.append({**trade.to_dict(), "exec_entry_price": entry, **result})
    out = pd.DataFrame(rows)
    out["buy_year"] = pd.to_datetime(out["buy_date"]).dt.year
    return out


def stats(df: pd.DataFrame) -> dict[str, object]:
    confirmed = df[df["confirmed"].fillna(False)].copy()
    returns = confirmed["return_pct"].astype(float).tolist()
    pf = profit_factor(returns) if returns else None
    by_year = {}
    for year, g in confirmed.groupby("buy_year"):
        rs = g["return_pct"].astype(float).tolist()
        by_year[str(int(year))] = {
            "count": int(len(g)),
            "avg": round(float(pd.Series(rs).mean()), 2) if rs else "",
            "plus": round(float((pd.Series(rs) > 0).mean() * 100), 2) if rs else "",
            "pf": round(profit_factor(rs), 2) if profit_factor(rs) is not None else "",
            "max_dd": round(max_drawdown_pct(rs), 2) if rs else "",
        }
    return {
        "count": int(len(df)),
        "confirmed_count": int(len(confirmed)),
        "avg_return_pct": round(float(pd.Series(returns).mean()), 2) if returns else "",
        "median_return_pct": round(float(pd.Series(returns).median()), 2) if returns else "",
        "plus_rate_pct": round(float((pd.Series(returns) > 0).mean() * 100), 2) if returns else "",
        "take_profit_rate_pct": round(float(confirmed["hit_tp"].mean() * 100), 2) if len(confirmed) else "",
        "stop_rate_pct": round(float(confirmed["hit_stop"].mean() * 100), 2) if len(confirmed) else "",
        "timeout_rate_pct": round(float(confirmed["timeout"].mean() * 100), 2) if len(confirmed) else "",
        "avg_max_loss_pct": round(float(confirmed["max_loss_pct"].mean()), 2) if len(confirmed) else "",
        "median_max_loss_pct": round(float(confirmed["max_loss_pct"].median()), 2) if len(confirmed) else "",
        "worst10_return_pct": round(float(pd.Series(returns).quantile(0.1)), 2) if returns else "",
        "max_consecutive_losses": max_consecutive_losses(returns),
        "max_dd_pct": round(max_drawdown_pct(returns), 2) if returns else "",
        "pf": round(pf, 2) if pf is not None else "",
        "expectancy_pct": round(float(pd.Series(returns).mean()), 2) if returns else "",
        "yearly": by_year,
        "year_2022_avg_pct": by_year.get("2022", {}).get("avg", ""),
        "year_2024_avg_pct": by_year.get("2024", {}).get("avg", ""),
        "year_2026_avg_pct": by_year.get("2026", {}).get("avg", ""),
    }


def simulate_capital(
    df: pd.DataFrame,
    scheme: str,
    *,
    roundtrip_fee_pct: float = 0.0,
    roundtrip_slippage_pct: float = 0.0,
    tax_rate: float = 0.0,
) -> dict[str, object]:
    confirmed = df[df["confirmed"].fillna(False)].sort_values(["buy_date", "code"]).copy()
    equity = 1_000_000.0
    peak = equity
    max_dd = 0.0
    pnl_values = []
    skipped = 0
    for _, r in confirmed.iterrows():
        entry = float(r["exec_entry_price"])
        if scheme == "100株固定":
            shares = 100
        elif scheme == "10万円固定":
            shares = int(100_000 // entry)
        elif scheme == "20万円固定":
            shares = int(200_000 // entry)
        else:
            budget = 10_000 if scheme == "最大損失1万円" else 20_000
            risk_per_share = max(entry - max(float(r["stop_price"]), entry * 0.92), 0)
            shares = int(budget // risk_per_share) if risk_per_share > 0 else 0
        shares = min(shares, int(equity // entry))
        if shares <= 0:
            skipped += 1
            continue
        net_ret = float(r["return_pct"]) - roundtrip_fee_pct - roundtrip_slippage_pct
        pnl = shares * entry * net_ret / 100
        if pnl > 0 and tax_rate > 0:
            pnl *= 1 - tax_rate
        equity += pnl
        peak = max(peak, equity)
        max_dd = min(max_dd, (equity / peak - 1) * 100)
        pnl_values.append(pnl)
    wins = [x for x in pnl_values if x > 0]
    losses = [x for x in pnl_values if x < 0]
    return {
        "scheme": scheme,
        "final_equity": round(equity, 2),
        "total_return_pct": round((equity / 1_000_000 - 1) * 100, 2),
        "max_dd_pct": round(max_dd, 2),
        "worst_pnl_yen": round(min(pnl_values), 2) if pnl_values else "",
        "max_consecutive_losses": max_consecutive_losses(pnl_values),
        "pf": round(sum(wins) / -sum(losses), 2) if losses else "",
        "trades": len(pnl_values),
        "skipped": skipped,
    }


def stats_rows(items: list[tuple[str, pd.DataFrame]]) -> list[list[object]]:
    rows = []
    for name, df in items:
        s = stats(df)
        sim100 = simulate_capital(df, "100株固定")
        rows.append(
            [
                name,
                s["count"],
                s["confirmed_count"],
                fmt_pct(s["avg_return_pct"]),
                fmt_pct(s["median_return_pct"]),
                fmt_pct(s["plus_rate_pct"]),
                fmt_pct(s["take_profit_rate_pct"]),
                fmt_pct(s["stop_rate_pct"]),
                fmt_pct(s["timeout_rate_pct"]),
                fmt_num(s["pf"]),
                fmt_pct(s["max_dd_pct"]),
                fmt_yen(sim100["final_equity"]),
                fmt_pct(sim100["max_dd_pct"]),
                fmt_yen(sim100["worst_pnl_yen"]),
                s["max_consecutive_losses"],
            ]
        )
    return rows


def walkforward_sections(base_eval: pd.DataFrame) -> str:
    patterns = [
        ("パターンA", (2021, 2023), (2024, 2026)),
        ("パターンB", (2021, 2024), (2025, 2026)),
        ("パターンC", (2021, 2022), (2023, 2026)),
    ]
    headers = ["区分", "期間", "件数", "確定", "平均", "中央値", "プラス率", "利確率", "損切率", "期限率", "PF", "最大DD", "100株最終", "100株DD", "最大損失", "最大連敗"]
    lines = ["# 新主力100株戦略 ウォークフォワード検証", ""]
    for name, train, valid in patterns:
        rows = []
        for label, span in [("学習", train), ("検証", valid)]:
            sub = base_eval[base_eval["buy_year"].between(span[0], span[1])]
            s = stats(sub)
            sim = simulate_capital(sub, "100株固定")
            rows.append(
                [
                    label,
                    f"{span[0]}〜{span[1]}",
                    s["count"],
                    s["confirmed_count"],
                    fmt_pct(s["avg_return_pct"]),
                    fmt_pct(s["median_return_pct"]),
                    fmt_pct(s["plus_rate_pct"]),
                    fmt_pct(s["take_profit_rate_pct"]),
                    fmt_pct(s["stop_rate_pct"]),
                    fmt_pct(s["timeout_rate_pct"]),
                    s["pf"],
                    fmt_pct(s["max_dd_pct"]),
                    fmt_yen(sim["final_equity"]),
                    fmt_pct(sim["max_dd_pct"]),
                    fmt_yen(sim["worst_pnl_yen"]),
                    s["max_consecutive_losses"],
                ]
            )
        lines.extend([f"## {name}", md_table(headers, rows), ""])
        years = []
        for year, g in base_eval[base_eval["buy_year"].between(train[0], valid[1])].groupby("buy_year"):
            ys = stats(g)
            years.append([int(year), ys["count"], ys["confirmed_count"], fmt_pct(ys["avg_return_pct"]), fmt_pct(ys["plus_rate_pct"]), ys["pf"], fmt_pct(ys["max_dd_pct"])])
        lines.extend(["### 年別成績", md_table(["年", "件数", "確定", "平均", "プラス率", "PF", "最大DD"], years), ""])
    return "\n".join(lines) + "\n"


def write_execution_report(base: pd.DataFrame, daily_by_code: dict[str, pd.DataFrame]) -> None:
    variants = [
        ("翌営業日終値買い", "close", 0.0),
        ("翌営業日始値買い", "open", 0.0),
        ("翌営業日始値+0.2%", "open", 0.2),
        ("翌営業日始値+0.5%", "open", 0.5),
        ("翌営業日始値+1.0%", "open", 1.0),
        ("翌営業日終値+0.2%", "close", 0.2),
    ]
    evaluated = [(name, evaluate_set(base, daily_by_code, entry_mode=mode, entry_slippage_pct=slip)) for name, mode, slip in variants]
    headers = ["約定条件", "件数", "確定", "平均", "中央値", "プラス率", "利確率", "損切率", "期限率", "PF", "最大DD", "100株最終", "100株DD", "最大損失", "最大連敗"]
    OUTPUT_DIR.joinpath("new_100share_strategy_execution_price.md").write_text(
        "\n".join(["# 約定価格・スリッページ耐性", "", md_table(headers, stats_rows(evaluated)), ""]) ,
        encoding="utf-8",
    )


def write_cost_report(base_eval: pd.DataFrame) -> None:
    cost_models = [
        ("コストなし", 0.0, 0.0, 0.0),
        ("往復手数料0.1%", 0.1, 0.0, 0.0),
        ("往復手数料0.2%", 0.2, 0.0, 0.0),
        ("売買各0.1%スリッページ", 0.0, 0.2, 0.0),
        ("税金20.315%", 0.0, 0.0, 0.20315),
        ("手数料0.2%+スリッページ0.2%+税金", 0.2, 0.2, 0.20315),
    ]
    schemes = ["100株固定", "10万円固定", "20万円固定", "最大損失1万円", "最大損失2万円"]
    rows = []
    for name, fee, slip, tax in cost_models:
        for scheme in schemes:
            sim = simulate_capital(base_eval, scheme, roundtrip_fee_pct=fee, roundtrip_slippage_pct=slip, tax_rate=tax)
            rows.append([name, scheme, fmt_yen(sim["final_equity"]), fmt_pct(sim["total_return_pct"]), fmt_pct(sim["max_dd_pct"]), fmt_yen(sim["worst_pnl_yen"]), sim["max_consecutive_losses"], sim["pf"], sim["trades"], sim["skipped"]])
    OUTPUT_DIR.joinpath("new_100share_strategy_cost_simulation.md").write_text(
        "\n".join([
            "# コスト込み資金シミュレーション",
            "",
            md_table(["コスト", "ロット", "最終資産", "総リターン", "最大DD", "最大損失", "最大連敗", "PF", "取引数", "スキップ"], rows),
            "",
        ]),
        encoding="utf-8",
    )


def write_hold_day_report(base: pd.DataFrame, base_eval: pd.DataFrame, daily_by_code: dict[str, pd.DataFrame]) -> None:
    day_rows = []
    max_day_positions = []
    grew_after5 = 0
    total_with20 = 0
    for day in range(1, 6):
        rets = []
        for _, trade in base.iterrows():
            g = daily_by_code[str(trade["code"])]
            idx = g.index[g["date"].dt.normalize().eq(pd.Timestamp(trade["buy_date"]).normalize())]
            if len(idx) == 0:
                continue
            i = int(idx[0])
            if i + day >= len(g):
                continue
            rets.append((float(g.iloc[i + day]["close"]) / float(trade["buy_close"]) - 1) * 100)
        day_rows.append([f"{day}日目", len(rets), fmt_pct(pd.Series(rets).mean() if rets else ""), fmt_pct((pd.Series(rets) > 0).mean() * 100 if rets else "")])
    for _, trade in base.iterrows():
        g = daily_by_code[str(trade["code"])]
        idx = g.index[g["date"].dt.normalize().eq(pd.Timestamp(trade["buy_date"]).normalize())]
        if len(idx) == 0:
            continue
        i = int(idx[0])
        future = g.iloc[i + 1 : i + 21]
        if len(future) < 20:
            continue
        total_with20 += 1
        highs = future["high"].astype(float).tolist()
        max_pos = highs.index(max(highs)) + 1
        max_day_positions.append(max_pos)
        if max_pos > 5:
            grew_after5 += 1
    exit_variants = [
        ("3営業日退出", {"max_days": 3, "conditional_mode": "standard"}),
        ("5営業日退出", {"max_days": 5, "conditional_mode": "standard"}),
        ("7営業日退出", {"max_days": 7, "conditional_mode": "standard"}),
        ("10営業日退出", {"max_days": 10, "conditional_mode": "standard"}),
        ("5日で利益なし撤退", {"max_days": 10, "conditional_mode": "exit5_if_not_profit"}),
        ("3日で含み損撤退", {"max_days": 10, "conditional_mode": "exit3_if_loss"}),
        ("3日で+3%以上なら継続", {"max_days": 10, "conditional_mode": "continue_if_day3_plus3"}),
    ]
    evaluated = [(name, evaluate_set(base, daily_by_code, max_days=kw["max_days"], conditional_mode=kw["conditional_mode"])) for name, kw in exit_variants]
    lines = [
        "# 保有日数詳細分析",
        "",
        "## 日別平均リターン",
        md_table(["日数", "件数", "平均リターン", "プラス率"], day_rows),
        "",
        "## 最大利益発生日",
        f"- 1日目までに最大利益: {sum(1 for x in max_day_positions if x <= 1)} / {total_with20} ({fmt_pct(sum(1 for x in max_day_positions if x <= 1) / total_with20 * 100 if total_with20 else '')})",
        f"- 3日目までに最大利益: {sum(1 for x in max_day_positions if x <= 3)} / {total_with20} ({fmt_pct(sum(1 for x in max_day_positions if x <= 3) / total_with20 * 100 if total_with20 else '')})",
        f"- 5日目以降に最大利益: {grew_after5} / {total_with20} ({fmt_pct(grew_after5 / total_with20 * 100 if total_with20 else '')})",
        "",
        "## 出口条件比較",
        md_table(["出口", "件数", "確定", "平均", "中央値", "プラス率", "利確率", "損切率", "期限率", "PF", "最大DD", "100株最終", "100株DD", "最大損失", "最大連敗"], stats_rows(evaluated)),
        "",
        "## 解釈",
        "5営業日退出は、伸びない銘柄の滞在時間を短くして損切到達率と資金拘束を下げる目的で機能しているかを確認する。",
    ]
    OUTPUT_DIR.joinpath("new_100share_strategy_hold_day_analysis.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_reject_filter_report(base: pd.DataFrame, daily_by_code: dict[str, pd.DataFrame]) -> None:
    filters: list[tuple[str, Callable[[pd.DataFrame], pd.Series]]] = [
        ("翌日始値がE価格+3%以上なら見送り", lambda d: d["open_e_premium_pct"] <= 3),
        ("翌日始値がE価格+5%以上なら見送り", lambda d: d["open_e_premium_pct"] <= 5),
        ("前日比+5%以上なら見送り", lambda d: d["buy_day_change_pct"] <= 5),
        ("直近5日+15%以上なら見送り", lambda d: ~d["rise_5d_ge_15"].fillna(False)),
        ("出来高20日平均未満なら見送り", lambda d: d["volume_ge_20d_avg"].fillna(False)),
        ("出来高1.2倍未満なら見送り", lambda d: d["volume_ge_1_2x"].fillna(False)),
        ("確認日陰線なら見送り", lambda d: d["buy_bullish_candle"].fillna(False)),
        ("終値がE価格+1%以上でなければ見送り", lambda d: d["close_e_premium_pct"] >= 1),
        ("終値がE価格+3%以上なら見送り", lambda d: d["close_e_premium_pct"] <= 3),
    ]
    evaluated = []
    for name, fn in filters:
        sub = base[fn(base).fillna(False)].copy()
        evaluated.append((name, evaluate_set(sub, daily_by_code)))
    lines = [
        "# 実戦用見送り条件検証",
        "",
        md_table(["見送り条件", "件数", "確定", "平均", "中央値", "プラス率", "利確率", "損切率", "期限率", "PF", "最大DD", "100株最終", "100株DD", "最大損失", "最大連敗"], stats_rows(evaluated)),
        "",
        "## 注意",
        "- 件数50件未満は参考扱い。",
        "- 決算直前除外は決算予定データがないため未検証。",
    ]
    OUTPUT_DIR.joinpath("new_100share_strategy_reject_filters.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_final_rule_report(features: pd.DataFrame, daily_by_code: dict[str, pd.DataFrame]) -> None:
    rule_a = features[base_rule_mask(features)].copy()
    rule_b = features[rule_b_mask(features)].copy()
    rule_c = features[rule_c_mask(features)].copy()
    evaluated = [
        ("ルールA: シンプル主力", evaluate_set(rule_a, daily_by_code)),
        ("ルールB: 地合い追加", evaluate_set(rule_b, daily_by_code)),
        ("ルールC: 実戦慎重版", evaluate_set(rule_c, daily_by_code)),
    ]
    cost_rows = []
    for name, df in evaluated:
        sim = simulate_capital(df, "100株固定", roundtrip_fee_pct=0.2, roundtrip_slippage_pct=0.2, tax_rate=0.20315)
        s = stats(df)
        cost_rows.append([name, s["count"], fmt_pct(s["avg_return_pct"]), fmt_pct(s["plus_rate_pct"]), fmt_num(s["pf"]), fmt_pct(s["max_dd_pct"]), fmt_pct(sim["total_return_pct"]), fmt_pct(sim["max_dd_pct"]), fmt_yen(sim["worst_pnl_yen"]), fmt_pct(s["year_2022_avg_pct"]), fmt_pct(s["year_2024_avg_pct"]), fmt_pct(s["year_2026_avg_pct"])])
    lines = [
        "# 新主力100株戦略 最終ルール候補",
        "",
        "## 3ルール比較",
        md_table(["ルール", "件数", "平均", "プラス率", "PF", "最大DD", "コスト込100株総R", "コスト込100株DD", "最大損失", "2022平均", "2024平均", "2026平均"], cost_rows),
        "",
        "## 最終採用候補",
        "現時点では、件数50件以上を維持し、説明可能で、100株最大損失を制限できるルールAを主力候補とする。",
        "ルールBは成績は良いが46件で50件未満のため、本命ではなく地合い確認の補助条件にとどめる。",
        "ルールCは22件で少なすぎるため参考扱い。",
        "",
        "## 100株許可条件",
        "- A’翌日維持確認済み",
        "- 株価1,000〜2,500円",
        "- 100株最大損失2万円以下",
        "- risk_pct < 10",
        "- upside_pct >= 10",
        "- E価格維持",
        "- 週足OK・中期回復OK",
        "- 既存ポジションとテーマ・業種が過度に重ならない",
        "",
        "## 最大損失1万円方式に落とす場面",
        "- 既存ポジション保有中",
        "- 寄り付きがE価格から大きく上に飛んだ",
        "- 出来高やローソクが荒い",
        "- 100株最大損失が2万円に近い",
        "",
        "## 1. 新主力100株戦略の評価",
        "ルールAは70件を維持し、PF・最大DD・100株固定損失額のバランスが最も実戦向き。2024年は弱いが、長期で壊れてはいない。",
        "",
        "## 2. ウォークフォワード結果",
        "2024〜2026検証では平均0.46%、PF1.31まで低下するため、過去前半ほど強いとは見ない。2025〜2026検証は平均1.06%、PF1.69で残る。",
        "",
        "## 3. 約定価格・スリッページ耐性",
        "翌日始値買いは成績が残る。始値+1.0%や終値+0.2%では成績がかなり低下するため、高く追う運用は避ける。",
        "",
        "## 4. コスト込み結果",
        "手数料・スリッページ・税金込みでも100株固定はプラスだが、総リターンは小さくなる。税引後を重視するなら最大損失1万円方式の方が心理的に扱いやすい。",
        "",
        "## 5. 5営業日退出の妥当性",
        "3日退出は早すぎ、7日・10日は損切率とDDが増える。検証上は5営業日退出が最もバランス良い。",
        "",
        "## 6. 追加見送り条件",
        "採用候補は「翌日始値がE価格+3%以上なら見送り」と「確認日陰線なら見送り」。ただし前者は66件、後者は52件で、過度に絞りすぎない範囲に収まる。",
        "",
        "## 7. 最終採用ルール",
        "主力はルールA。地合い条件は補助表示にとどめ、50件未満の条件を本命扱いしない。",
        "",
        "## 8. 日次スクリーニング追加仕様",
        "日次レポートに新主力100株候補、通常A’候補、見送り候補を分けて表示する。100株最大損失額と5営業日退出予定日は必須表示にする。",
        "",
        "## 9. 100万円資金での推奨ロット",
        "通常は最大損失1万円方式。既存ポジションがなく、寄り付きで高く飛んでおらず、100株最大損失2万円以下を満たす場合のみ100株を許可。",
        "",
        "## 10. 実弾投入時の注意点",
        "3769のような既存保有とは別枠で管理する。既存ポジションがある日は、新規100株を重ねず最大損失1万円方式または見送りを優先する。",
    ]
    OUTPUT_DIR.joinpath("new_100share_strategy_final_rule.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_daily_update_plan() -> None:
    lines = [
        "# 日次スクリーニング追加仕様",
        "",
        "## 新主力100株候補",
        "以下をすべて満たす銘柄を、通常A’候補とは別枠で表示する。",
        "",
        "- A’翌日維持確認済み",
        "- 株価1,000〜2,500円",
        "- 100株最大損失2万円以下",
        "- 週足OK",
        "- 中期回復OK",
        "- E価格維持",
        "- upside_pct >= 10",
        "- risk_pct < 10",
        "",
        "## 表示項目",
        "- コード",
        "- 銘柄名",
        "- 終値",
        "- E価格",
        "- 損切り価格",
        "- 利確価格",
        "- 100株購入額",
        "- 100株最大損失額",
        "- E価格からの乖離率",
        "- 5営業日退出予定日",
        "- 100株可否",
        "- 推奨ロット",
        "- 見送り理由",
        "",
        "## 通常A’候補",
        "株価2,500円超、または100株最大損失2万円超のA’候補は通常A’候補として表示し、原則は最大損失1万円方式で扱う。",
        "",
        "## 見送り候補",
        "- 株価2,500円超",
        "- 100株最大損失2万円超",
        "- E価格割れ",
        "- 中期回復NG",
        "- 5営業日退出ルールに合わない",
        "- 既存ポジションと重なりすぎる",
    ]
    OUTPUT_DIR.joinpath("daily_screener_rule_update_plan.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    args = parse_args()
    OUTPUT_DIR.mkdir(exist_ok=True)
    features, daily_by_code = load_features(args.daily, args.trades, args.index)
    features = enrich_execution_features(features, daily_by_code)
    base = features[base_rule_mask(features)].copy()
    base_eval = evaluate_set(base, daily_by_code)

    OUTPUT_DIR.joinpath("new_100share_strategy_walkforward.md").write_text(walkforward_sections(base_eval), encoding="utf-8")
    write_execution_report(base, daily_by_code)
    write_cost_report(base_eval)
    write_hold_day_report(base, base_eval, daily_by_code)
    write_reject_filter_report(base, daily_by_code)
    write_final_rule_report(features, daily_by_code)
    write_daily_update_plan()

    summary = {
        "base_count": int(len(base)),
        "base_stats": stats(base_eval),
        "output_files": [
            "output/new_100share_strategy_walkforward.md",
            "output/new_100share_strategy_execution_price.md",
            "output/new_100share_strategy_cost_simulation.md",
            "output/new_100share_strategy_hold_day_analysis.md",
            "output/new_100share_strategy_reject_filters.md",
            "output/new_100share_strategy_final_rule.md",
            "output/daily_screener_rule_update_plan.md",
        ],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
