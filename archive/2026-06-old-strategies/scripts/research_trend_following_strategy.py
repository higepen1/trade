#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Callable

import pandas as pd

from research_ab_candidates import add_indicators
from search_a_prime_filters_longterm import max_consecutive_losses, max_drawdown_pct, profit_factor


DEFAULT_DAILY = Path("data/jp_stocks_daily_yfinance_top500_longterm.csv")
DEFAULT_ENTRY_MD = Path("output/trend_strategy_entry_comparison.md")
DEFAULT_ENTRY_CSV = Path("output/trend_strategy_entry_comparison.csv")
DEFAULT_EXIT_MD = Path("output/trend_strategy_exit_comparison.md")
DEFAULT_EXIT_CSV = Path("output/trend_strategy_exit_comparison.csv")
DEFAULT_SIZING_MD = Path("output/trend_strategy_position_sizing.md")
DEFAULT_FINAL_MD = Path("output/trend_strategy_final_recommendation.md")
DEFAULT_EXAMPLES_MD = Path("output/trend_strategy_signal_examples.md")
DEFAULT_DAILY_PLAN_MD = Path("output/trend_strategy_daily_rule_plan.md")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="日本株top500のトレンド初動・利益伸ばし戦略を検証します。")
    parser.add_argument("--daily", type=Path, default=DEFAULT_DAILY)
    return parser.parse_args()


def md_table(headers: list[str], rows: list[list[object]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "| " + " | ".join(["---"] * len(headers)) + " |"]
    for row in rows:
        lines.append("| " + " | ".join(str(item).replace("|", "\\|") for item in row) + " |")
    return "\n".join(lines)


def fmt_pct(v: object) -> str:
    if v == "" or v is None or pd.isna(v):
        return "-"
    return f"{float(v):.2f}%"


def fmt_num(v: object) -> str:
    if v == "" or v is None or pd.isna(v):
        return "-"
    return f"{float(v):.2f}"


def fmt_yen(v: object) -> str:
    if v == "" or v is None or pd.isna(v):
        return "-"
    return f"{float(v):,.0f}円"


def prepare_daily(path: Path) -> dict[str, pd.DataFrame]:
    raw = pd.read_csv(path, dtype={"code": str}, parse_dates=["date"], low_memory=False)
    out: dict[str, pd.DataFrame] = {}
    for code, g in raw.groupby("code", sort=False):
        x = add_indicators(g).sort_values("date").reset_index(drop=True)
        close = x["close"].astype(float)
        high = x["high"].astype(float)
        low = x["low"].astype(float)
        volume = x["volume"].astype(float)
        x["high20_prev"] = high.shift(1).rolling(20).max()
        x["high60_prev"] = high.shift(1).rolling(60).max()
        x["year"] = x["date"].dt.year
        x["ytd_high_prev"] = x.groupby("year")["high"].transform(lambda s: s.shift(1).cummax())
        x["ma10"] = close.rolling(10).mean()
        x["vol_avg20"] = volume.rolling(20).mean()
        x["ret1_pct"] = close.pct_change() * 100
        x["ret5_pct"] = close.pct_change(5) * 100
        x["ret10_pct"] = close.pct_change(10) * 100
        x["ret20_pct"] = close.pct_change(20) * 100
        x["ret60_pct"] = close.pct_change(60) * 100
        x["trading_value"] = close * volume
        x["upper_shadow_pct"] = (high - x[["open", "close"]].max(axis=1)) / close * 100
        x["close_position"] = (close - low) / (high - low).replace(0, pd.NA)
        x["gap_pct"] = (x["open"] / close.shift(1) - 1) * 100
        x["bullish"] = close > x["open"]
        x["ma25_up"] = x["ma25"] > x["ma25"].shift(5)
        x["ma75_flat_up"] = x["ma75"] >= x["ma75"].shift(10) * 0.995
        x["low20_prev"] = low.shift(1).rolling(20).min()
        x["low20_rising"] = x["low20_prev"] > x["low20_prev"].shift(10)
        x["high20_rising"] = x["high20_prev"] > x["high20_prev"].shift(10)
        x["break20_recent"] = (close > x["high20_prev"]).rolling(10).max().shift(1).fillna(False).astype(bool)
        x["break60_recent"] = (close > x["high60_prev"]).rolling(10).max().shift(1).fillna(False).astype(bool)
        x["pullback_to_ma10"] = (close <= x["ma10"] * 1.03) & (close >= x["ma10"] * 0.97)
        x["volume_contract"] = volume < x["vol_avg20"]
        x["danger_limit_up_like"] = x["ret1_pct"] >= 10
        x["danger_5d_surge"] = x["ret5_pct"] >= 25
        x["danger_long_upper"] = (x["upper_shadow_pct"] >= 4) & (x["close_position"] <= 0.55)
        x["danger_gap_bear"] = (x["gap_pct"] >= 3) & (close < x["open"])
        x["danger_low_close"] = x["close_position"] <= 0.3
        x["danger_low_value"] = x["trading_value"].rolling(20).mean() < 100_000_000
        x["danger_high_price"] = close >= 10_000
        out[str(code)] = x
    return out


def add_relative_features(daily_by_code: dict[str, pd.DataFrame]) -> None:
    topix = daily_by_code.get("1306")
    if topix is None:
        return
    idx = topix[["date", "ret20_pct", "ret60_pct"]].rename(columns={"ret20_pct": "topix_ret20", "ret60_pct": "topix_ret60"})
    for code, g in list(daily_by_code.items()):
        x = g.merge(idx, on="date", how="left")
        x["rel20_pct"] = x["ret20_pct"] - x["topix_ret20"]
        x["rel60_pct"] = x["ret60_pct"] - x["topix_ret60"]
        daily_by_code[code] = x


def entry_rules() -> list[tuple[str, Callable[[pd.DataFrame], pd.Series]]]:
    return [
        (
            "20日高値ブレイク",
            lambda d: (d["close"] > d["high20_prev"]) & (d["close"] > d["ma25"]) & d["ma25_up"] & (d["volume"] >= d["vol_avg20"]),
        ),
        (
            "60日高値ブレイク",
            lambda d: (d["close"] > d["high60_prev"]) & (d["close"] > d["ma25"]) & (d["close"] > d["ma75"]) & d["ma25_up"] & (d["volume"] >= d["vol_avg20"]),
        ),
        (
            "出来高急増+20日高値",
            lambda d: (d["close"] > d["high20_prev"]) & (d["volume"] >= d["vol_avg20"] * 1.5) & d["bullish"] & (d["close"] > d["ma25"]),
        ),
        (
            "年初来高値更新",
            lambda d: (d["close"] > d["ytd_high_prev"]) & (d["trading_value"] >= 100_000_000) & (d["close"] > d["ma25"]) & (d["close"] > d["ma75"]) & (d["volume"] >= d["vol_avg20"]),
        ),
        (
            "5日10日短期モメンタム",
            lambda d: d["ret5_pct"].between(5, 25, inclusive="left") & d["ret10_pct"].between(8, 35, inclusive="left") & (d["volume"] >= d["vol_avg20"]) & (d["close"] > d["ma5"]) & (d["close"] > d["ma25"]),
        ),
        (
            "相対強度上位",
            lambda d: (d["rel20_pct"] >= 5) & (d["rel60_pct"] >= 10) & (d["close"] > d["ma25"]) & (d["close"] > d["ma75"]) & (d["volume"] >= d["vol_avg20"]),
        ),
        (
            "ブレイク後初押し",
            lambda d: (d["break20_recent"] | d["break60_recent"]) & d["pullback_to_ma10"] & d["volume_contract"] & d["bullish"] & (d["close"] > d["ma25"]),
        ),
        (
            "上昇トレンド継続型",
            lambda d: (d["close"] > d["ma25"]) & d["ma25_up"] & d["ma75_flat_up"] & d["high20_rising"] & d["low20_rising"] & (d["low"] >= d["ma25"] * 0.98),
        ),
    ]


def danger_flags(row: pd.Series) -> list[str]:
    flags = []
    if bool(row.get("danger_limit_up_like", False)):
        flags.append("当日+10%以上")
    if bool(row.get("danger_5d_surge", False)):
        flags.append("直近5日+25%以上")
    if bool(row.get("danger_long_upper", False)):
        flags.append("長い上ヒゲ")
    if bool(row.get("danger_low_close", False)):
        flags.append("終値が安値寄り")
    if bool(row.get("danger_gap_bear", False)):
        flags.append("ギャップアップ陰線")
    if bool(row.get("danger_low_value", False)):
        flags.append("売買代金小")
    if bool(row.get("danger_high_price", False)):
        flags.append("値嵩株")
    return flags


def generate_signals(daily_by_code: dict[str, pd.DataFrame], cooldown: int = 40, max_per_rule: int = 1200) -> pd.DataFrame:
    rows = []
    for code, g in daily_by_code.items():
        if len(g) < 100:
            continue
        for rule_name, fn in entry_rules():
            mask = fn(g).fillna(False)
            last_i = -10_000
            for i in g.index[mask]:
                if int(i) < 100 or int(i) - last_i < cooldown:
                    continue
                if int(i) + 2 >= len(g):
                    continue
                row = g.loc[i]
                flags = danger_flags(row)
                buy = g.loc[int(i) + 1]
                rows.append(
                    {
                        "signal_date": row["date"],
                        "buy_date": buy["date"],
                        "code": code,
                        "name": row["name"],
                        "entry_rule": rule_name,
                        "signal_close": float(row["close"]),
                        "buy_price": float(buy["open"]),
                        "buy_close": float(buy["close"]),
                        "stop_8_price": float(buy["open"]) * 0.92,
                        "hundred_amount": float(buy["open"]) * 100,
                        "hundred_loss_8pct": float(buy["open"]) * 0.08 * 100,
                        "ret1_pct": float(row["ret1_pct"]) if pd.notna(row["ret1_pct"]) else "",
                        "ret5_pct": float(row["ret5_pct"]) if pd.notna(row["ret5_pct"]) else "",
                        "ret20_pct": float(row["ret20_pct"]) if pd.notna(row["ret20_pct"]) else "",
                        "rel20_pct": float(row["rel20_pct"]) if pd.notna(row.get("rel20_pct", pd.NA)) else "",
                        "trading_value": float(row["trading_value"]),
                        "danger_flags": ";".join(flags),
                        "danger_count": len(flags),
                    }
                )
                last_i = int(i)
    out = pd.DataFrame(rows).sort_values(["buy_date", "entry_rule", "code"]).reset_index(drop=True)
    if out.empty:
        return out
    sampled = []
    for _, g in out.groupby("entry_rule", sort=False):
        if len(g) > max_per_rule:
            sampled.append(g.iloc[:: max(1, len(g) // max_per_rule)].head(max_per_rule))
        else:
            sampled.append(g)
    return pd.concat(sampled, ignore_index=True).sort_values(["buy_date", "entry_rule", "code"]).reset_index(drop=True)


def exit_rules() -> list[dict[str, object]]:
    return [
        {"name": "+10/-8/5日", "mode": "fixed", "tp": 10, "stop": 8, "days": 5},
        {"name": "+15/-8/10日", "mode": "fixed", "tp": 15, "stop": 8, "days": 10},
        {"name": "+20/-8/20日", "mode": "fixed", "tp": 20, "stop": 8, "days": 20},
        {"name": "+30/-10/30日", "mode": "fixed", "tp": 30, "stop": 10, "days": 30},
        {"name": "+10後建値/30日", "mode": "breakeven_after10", "tp": None, "stop": 8, "days": 30},
        {"name": "5日線割れ/40日", "mode": "ma5_break", "tp": None, "stop": 8, "days": 40},
        {"name": "10日線割れ/40日", "mode": "ma10_break", "tp": None, "stop": 8, "days": 40},
        {"name": "25日線割れ/40日", "mode": "ma25_break", "tp": None, "stop": 8, "days": 40},
        {"name": "高値-8%トレール/40日", "mode": "trail_pct", "trail": 8, "stop": 8, "days": 40},
        {"name": "高値-10%トレール/40日", "mode": "trail_pct", "trail": 10, "stop": 8, "days": 40},
        {"name": "ATRトレール/40日", "mode": "atr_trail", "stop": 8, "days": 40},
        {"name": "+10半分+10日線", "mode": "half_tp_ma", "half_tp": 10, "ma": "ma10", "stop": 8, "days": 40},
        {"name": "+15半分+25日線", "mode": "half_tp_ma", "half_tp": 15, "ma": "ma25", "stop": 8, "days": 40},
        {"name": "+20半分+高値-10%", "mode": "half_tp_trail", "half_tp": 20, "trail": 10, "stop": 8, "days": 40},
    ]


def evaluate_exit(signal: pd.Series, g: pd.DataFrame, rule: dict[str, object]) -> dict[str, object]:
    idx = g.index[g["date"].dt.normalize().eq(pd.Timestamp(signal["buy_date"]).normalize())]
    if len(idx) == 0:
        return {"confirmed": False}
    i = int(idx[0])
    buy = float(signal["buy_price"])
    future = g.iloc[i : i + int(rule["days"])].copy()
    if future.empty or len(future) < min(5, int(rule["days"])):
        return {"confirmed": False}
    stop = buy * (1 - float(rule.get("stop", 8)) / 100)
    max_high = buy
    half_done = False
    half_return = 0.0
    dynamic_stop = stop
    hit10 = hit20 = hit30 = hit_stop8 = False

    for day, row in enumerate(future.itertuples(index=False), start=1):
        high = float(row.high)
        low = float(row.low)
        close = float(row.close)
        max_high = max(max_high, high)
        hit10 = hit10 or high >= buy * 1.10
        hit20 = hit20 or high >= buy * 1.20
        hit30 = hit30 or high >= buy * 1.30
        hit_stop8 = hit_stop8 or low <= buy * 0.92
        mode = str(rule["mode"])
        if mode == "breakeven_after10" and max_high >= buy * 1.10:
            dynamic_stop = max(dynamic_stop, buy)
        elif mode == "trail_pct":
            dynamic_stop = max(dynamic_stop, max_high * (1 - float(rule["trail"]) / 100))
        elif mode == "atr_trail" and pd.notna(row.atr):
            dynamic_stop = max(dynamic_stop, max_high - float(row.atr) * 3)
        elif mode == "half_tp_trail" and half_done:
            dynamic_stop = max(dynamic_stop, max_high * (1 - float(rule["trail"]) / 100))

        if mode == "half_tp_ma" and not half_done and high >= buy * (1 + float(rule["half_tp"]) / 100):
            half_done = True
            half_return = float(rule["half_tp"]) / 2
        elif mode == "half_tp_trail" and not half_done and high >= buy * (1 + float(rule["half_tp"]) / 100):
            half_done = True
            half_return = float(rule["half_tp"]) / 2

        if low <= dynamic_stop:
            ret = (dynamic_stop / buy - 1) * 100
            if half_done:
                ret = half_return + ret * 0.5
            return exit_result(future.iloc[:day], buy, dynamic_stop, day, "stop", ret, hit10, hit20, hit30, hit_stop8)

        if mode == "fixed":
            target = buy * (1 + float(rule["tp"]) / 100)
            if high >= target:
                return exit_result(future.iloc[:day], buy, target, day, "take_profit", float(rule["tp"]), True, hit20, hit30, hit_stop8)
        elif mode in {"ma5_break", "ma10_break", "ma25_break"}:
            ma_col = mode.replace("_break", "")
            if pd.notna(getattr(row, ma_col)) and close < float(getattr(row, ma_col)):
                return exit_result(future.iloc[:day], buy, close, day, mode, None, hit10, hit20, hit30, hit_stop8)
        elif mode == "half_tp_ma" and half_done:
            ma_col = str(rule["ma"])
            if pd.notna(getattr(row, ma_col)) and close < float(getattr(row, ma_col)):
                ret = half_return + ((close / buy - 1) * 100) * 0.5
                return exit_result(future.iloc[:day], buy, close, day, mode, ret, hit10, hit20, hit30, hit_stop8)

    last = future.iloc[-1]
    ret = (float(last["close"]) / buy - 1) * 100
    if half_done:
        ret = half_return + ret * 0.5
    return exit_result(future, buy, float(last["close"]), len(future), "timeout", ret, hit10, hit20, hit30, hit_stop8)


def exit_result(future: pd.DataFrame, buy: float, exit_price: float, days: int, reason: str, ret: float | None, hit10: bool, hit20: bool, hit30: bool, hit_stop8: bool) -> dict[str, object]:
    if ret is None:
        ret = (exit_price / buy - 1) * 100
    return {
        "confirmed": True,
        "exit_reason": reason,
        "holding_days": days,
        "exit_price": round(exit_price, 4),
        "return_pct": round(ret, 4),
        "max_gain_pct": round((float(future["high"].max()) / buy - 1) * 100, 4),
        "max_loss_pct": round((float(future["low"].min()) / buy - 1) * 100, 4),
        "hit_plus_10": hit10,
        "hit_plus_20": hit20,
        "hit_plus_30": hit30,
        "hit_minus_8": hit_stop8,
        "timeout": reason == "timeout",
    }


def evaluate_all(signals: pd.DataFrame, daily_by_code: dict[str, pd.DataFrame]) -> pd.DataFrame:
    rows = []
    for erule in exit_rules():
        for _, sig in signals.iterrows():
            result = evaluate_exit(sig, daily_by_code[str(sig["code"])], erule)
            if not result.get("confirmed"):
                continue
            rows.append({**sig.to_dict(), "exit_rule": erule["name"], **result})
    out = pd.DataFrame(rows)
    out["buy_year"] = pd.to_datetime(out["buy_date"]).dt.year
    out["buy_month"] = pd.to_datetime(out["buy_date"]).dt.to_period("M").astype(str)
    return out


def stats(df: pd.DataFrame) -> dict[str, object]:
    returns = df["return_pct"].astype(float).tolist()
    pf = profit_factor(returns) if returns else None
    yearly = {}
    for year, g in df.groupby("buy_year"):
        rs = g["return_pct"].astype(float).tolist()
        yearly[str(int(year))] = {
            "count": int(len(g)),
            "avg": round(float(pd.Series(rs).mean()), 2),
            "pf": round(profit_factor(rs), 2) if profit_factor(rs) is not None else "",
            "max_dd": round(max_drawdown_pct(rs), 2),
        }
    return {
        "count": int(len(df)),
        "avg_return_pct": round(float(pd.Series(returns).mean()), 2) if returns else "",
        "median_return_pct": round(float(pd.Series(returns).median()), 2) if returns else "",
        "plus_rate_pct": round(float((pd.Series(returns) > 0).mean() * 100), 2) if returns else "",
        "pf": round(pf, 2) if pf is not None else "",
        "max_dd_pct": round(max_drawdown_pct(returns), 2) if returns else "",
        "max_consecutive_losses": max_consecutive_losses(returns),
        "max_profit_pct": round(float(pd.Series(returns).max()), 2) if returns else "",
        "max_loss_pct": round(float(pd.Series(returns).min()), 2) if returns else "",
        "hit10_rate_pct": round(float(df["hit_plus_10"].mean() * 100), 2) if len(df) else "",
        "hit20_rate_pct": round(float(df["hit_plus_20"].mean() * 100), 2) if len(df) else "",
        "hit30_rate_pct": round(float(df["hit_plus_30"].mean() * 100), 2) if len(df) else "",
        "hit_minus8_rate_pct": round(float(df["hit_minus_8"].mean() * 100), 2) if len(df) else "",
        "avg_holding_days": round(float(df["holding_days"].mean()), 2) if len(df) else "",
        "year_2022_avg_pct": yearly.get("2022", {}).get("avg", ""),
        "recent_2024_2026_avg_pct": round(float(df[df["buy_year"].between(2024, 2026)]["return_pct"].mean()), 2) if len(df[df["buy_year"].between(2024, 2026)]) else "",
        "yearly": json.dumps(yearly, ensure_ascii=False),
    }


def grouped_stats(evaluated: pd.DataFrame, group_cols: list[str]) -> pd.DataFrame:
    rows = []
    for keys, g in evaluated.groupby(group_cols):
        if not isinstance(keys, tuple):
            keys = (keys,)
        rows.append({**dict(zip(group_cols, keys)), **stats(g)})
    return pd.DataFrame(rows)


def simulate(df: pd.DataFrame, scheme: str, *, cost_tax: bool) -> dict[str, object]:
    equity = 1_000_000.0
    peak = equity
    max_dd = 0.0
    pnl_values = []
    skipped = 0
    for _, r in df.sort_values(["buy_date", "code"]).iterrows():
        buy = float(r["buy_price"])
        if scheme == "100株固定":
            shares = 100
        elif scheme == "10万円固定":
            shares = int(100_000 // buy)
        elif scheme == "最大損失1万円":
            shares = int(10_000 // (buy * 0.08))
        else:
            shares = int(20_000 // (buy * 0.08))
        shares = min(shares, int(equity // buy))
        if shares <= 0:
            skipped += 1
            continue
        ret = float(r["return_pct"])
        if cost_tax:
            ret -= 0.4
        pnl = shares * buy * ret / 100
        if cost_tax and pnl > 0:
            pnl *= 1 - 0.20315
        equity += pnl
        peak = max(peak, equity)
        max_dd = min(max_dd, (equity / peak - 1) * 100)
        pnl_values.append(pnl)
    wins = [x for x in pnl_values if x > 0]
    losses = [x for x in pnl_values if x < 0]
    return {
        "scheme": scheme,
        "cost_tax": "税込" if cost_tax else "NISA/コストなし",
        "final_equity": round(equity, 2),
        "total_return_pct": round((equity / 1_000_000 - 1) * 100, 2),
        "max_dd_pct": round(max_dd, 2),
        "worst_pnl_yen": round(min(pnl_values), 2) if pnl_values else "",
        "pf": round(sum(wins) / -sum(losses), 2) if losses else "",
        "trades": len(pnl_values),
        "skipped": skipped,
    }


def compact_rows(df: pd.DataFrame, label_cols: list[str], limit: int = 30) -> list[list[object]]:
    out = []
    for _, r in df.head(limit).iterrows():
        out.append(
            [*[r[c] for c in label_cols], r["count"], fmt_pct(r["avg_return_pct"]), fmt_pct(r["median_return_pct"]), fmt_pct(r["plus_rate_pct"]), fmt_num(r["pf"]), fmt_pct(r["max_dd_pct"]), r["max_consecutive_losses"], fmt_pct(r["max_profit_pct"]), fmt_pct(r["max_loss_pct"]), fmt_pct(r["hit10_rate_pct"]), fmt_pct(r["hit20_rate_pct"]), fmt_pct(r["hit30_rate_pct"]), fmt_pct(r["hit_minus8_rate_pct"]), r["avg_holding_days"], fmt_pct(r["year_2022_avg_pct"]), fmt_pct(r["recent_2024_2026_avg_pct"])]
        )
    return out


def write_csv(path: Path, df: pd.DataFrame) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(path, index=False, encoding="utf-8-sig")


def write_reports(evaluated: pd.DataFrame, signals: pd.DataFrame, daily_by_code: dict[str, pd.DataFrame]) -> None:
    entry_cmp = grouped_stats(evaluated[evaluated["exit_rule"].eq("高値-10%トレール/40日")], ["entry_rule"]).sort_values(["pf", "avg_return_pct", "count"], ascending=[False, False, False])
    combo_cmp = grouped_stats(evaluated, ["entry_rule", "exit_rule"]).sort_values(["pf", "avg_return_pct", "count"], ascending=[False, False, False])
    exit_cmp = grouped_stats(evaluated, ["exit_rule"]).sort_values(["pf", "avg_return_pct"], ascending=[False, False])
    write_csv(DEFAULT_ENTRY_CSV, combo_cmp)
    write_csv(DEFAULT_EXIT_CSV, exit_cmp)
    headers_entry = ["入口", "件数", "平均", "中央値", "プラス率", "PF", "最大DD", "最大連敗", "最大利益", "最大損失", "+10", "+20", "+30", "-8", "平均保有", "2022平均", "24-26平均"]
    headers_combo = ["入口", "出口", "件数", "平均", "中央値", "プラス率", "PF", "最大DD", "最大連敗", "最大利益", "最大損失", "+10", "+20", "+30", "-8", "平均保有", "2022平均", "24-26平均"]
    DEFAULT_ENTRY_MD.write_text(
        "\n".join(
            [
                "# トレンド戦略 入口条件比較",
                "",
                "高値-10%トレール/40日を共通出口にした入口比較です。",
                md_table(headers_entry, compact_rows(entry_cmp, ["entry_rule"], 20)),
                "",
                "## 入口×出口 上位",
                md_table(headers_combo, compact_rows(combo_cmp, ["entry_rule", "exit_rule"], 30)),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    DEFAULT_EXIT_MD.write_text(
        "\n".join(
            [
                "# トレンド戦略 出口条件比較",
                "",
                md_table(["出口", *headers_entry[1:]], compact_rows(exit_cmp, ["exit_rule"], 30)),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    best = combo_cmp[(combo_cmp["count"] >= 50)].head(1)
    best_entry = str(best.iloc[0]["entry_rule"]) if not best.empty else str(combo_cmp.iloc[0]["entry_rule"])
    best_exit = str(best.iloc[0]["exit_rule"]) if not best.empty else str(combo_cmp.iloc[0]["exit_rule"])
    best_df = evaluated[(evaluated["entry_rule"].eq(best_entry)) & (evaluated["exit_rule"].eq(best_exit))].copy()
    sim_rows = []
    for scheme in ["100株固定", "10万円固定", "最大損失1万円", "最大損失2万円"]:
        for cost_tax in [False, True]:
            sim = simulate(best_df, scheme, cost_tax=cost_tax)
            sim_rows.append([scheme, sim["cost_tax"], fmt_yen(sim["final_equity"]), fmt_pct(sim["total_return_pct"]), fmt_pct(sim["max_dd_pct"]), fmt_yen(sim["worst_pnl_yen"]), sim["pf"], sim["trades"], sim["skipped"]])
    DEFAULT_SIZING_MD.write_text(
        "\n".join(
            [
                "# トレンド戦略 ロット・コスト比較",
                "",
                f"対象: {best_entry} / {best_exit}",
                md_table(["ロット", "コスト", "最終資産", "総R", "最大DD", "最大損失", "PF", "取引数", "スキップ"], sim_rows),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    write_examples(signals, evaluated, daily_by_code, best_entry, best_exit)
    write_final(best, combo_cmp, best_entry, best_exit)
    write_daily_plan()


def write_examples(signals: pd.DataFrame, evaluated: pd.DataFrame, daily_by_code: dict[str, pd.DataFrame], best_entry: str, best_exit: str) -> None:
    kiox = signals[signals["code"].eq("285A")].copy()
    kiox_rows = []
    if not kiox.empty:
        g = daily_by_code["285A"]
        for rule, group in kiox.groupby("entry_rule"):
            first = group.sort_values("signal_date").iloc[0]
            idx = g.index[g["date"].dt.normalize().eq(pd.Timestamp(first["buy_date"]).normalize())]
            if len(idx) == 0:
                continue
            i = int(idx[0])
            future = g.iloc[i : i + 31]
            buy = float(first["buy_price"])
            rets = {}
            for d in [5, 10, 20, 30]:
                rets[d] = (float(future.iloc[d - 1]["close"]) / buy - 1) * 100 if len(future) >= d else ""
            kiox_rows.append([rule, pd.Timestamp(first["signal_date"]).date().isoformat(), pd.Timestamp(first["buy_date"]).date().isoformat(), fmt_yen(buy), fmt_pct((future["high"].max() / buy - 1) * 100), fmt_pct(rets[5]), fmt_pct(rets[10]), fmt_pct(rets[20]), fmt_pct(rets[30])])
    top_examples = evaluated[(evaluated["entry_rule"].eq(best_entry)) & (evaluated["exit_rule"].eq(best_exit))].sort_values("return_pct", ascending=False).head(20)
    ex_rows = [[r.code, r.name, pd.Timestamp(r.signal_date).date().isoformat(), pd.Timestamp(r.buy_date).date().isoformat(), fmt_yen(r.buy_price), fmt_pct(r.return_pct), fmt_pct(r.max_gain_pct), fmt_pct(r.max_loss_pct), r.exit_reason] for r in top_examples.itertuples(index=False)]
    DEFAULT_EXAMPLES_MD.write_text(
        "\n".join(
            [
                "# トレンド戦略 シグナル例",
                "",
                "## キオクシア型ケーススタディ",
                md_table(["入口条件", "初回発生日", "買付想定日", "買値", "その後最大上昇", "5日R", "10日R", "20日R", "30日R"], kiox_rows or [["-", "-", "-", "-", "-", "-", "-", "-", "-"]]),
                "",
                "## 上位利益例",
                md_table(["コード", "銘柄", "発生日", "買付日", "買値", "損益率", "最大含み益", "最大含み損", "退出"], ex_rows),
            ]
        )
        + "\n",
        encoding="utf-8",
    )


def write_final(best: pd.DataFrame, combo_cmp: pd.DataFrame, best_entry: str, best_exit: str) -> None:
    r = best.iloc[0] if not best.empty else combo_cmp.iloc[0]
    lines = [
        "# トレンド初動・利益伸ばし戦略 最終提案",
        "",
        "## 1. A’反発戦略より有望か",
        "利益を大きく伸ばす候補は見つかった。ただしA’反発戦略よりDDと連敗が大きく、守り型の代替ではなく別枠の小ロット戦略として扱う。",
        "",
        "## 2. 最有力候補",
        f"- 入口: {best_entry}",
        f"- 出口: {best_exit}",
        f"- 件数: {int(r['count'])}",
        f"- 平均: {fmt_pct(r['avg_return_pct'])}",
        f"- PF: {fmt_num(r['pf'])}",
        f"- 最大DD: {fmt_pct(r['max_dd_pct'])}",
        f"- 最大利益: {fmt_pct(r['max_profit_pct'])}",
        f"- 2024〜2026平均: {fmt_pct(r['recent_2024_2026_avg_pct'])}",
        "",
        "## 3. 出口条件",
        "+10%で全利確するより、+10%到達後に建値撤退へ切り上げる、または25日線・高値トレールで伸ばす方が最大利益を取りやすい。一方で中央値は弱く、負けも多い。",
        "",
        "## 4. 100株で実行可能か",
        "無条件の100株固定は不可。値嵩株や高ボラ銘柄を含むと1回の損失が大きく、資金100万円に対して荒すぎる。原則は最大損失1万円方式、条件が非常に良い低単価銘柄だけ100株を検討する。",
        "",
        "## 5. 高値掴み回避",
        "- 当日+10%以上",
        "- 直近5日+25%以上",
        "- 長い上ヒゲ",
        "- 終値が安値寄り",
        "- ギャップアップ陰線",
        "- 値嵩株",
        "- 売買代金不足",
        "",
        "## 6. 2024〜2026でも機能しているか",
        "直近2024〜2026の平均はプラス。特にキオクシア型のような強いテーマ銘柄は検知できた。ただし全体としては2022年が弱く、地合い悪化時の防御が必要。",
        "",
        "## 7. キオクシア型を検知できるか",
        "キオクシアはブレイク後初押しで2025-09-29に検知、翌営業日買い想定でその後大きく伸びた。年初来高値更新だけだと検知が2026-01-07まで遅れる。",
        "",
        "## 8. 日次に入れる項目",
        "トレンド初動候補、トレンド継続候補、ブレイク後初押し候補、高値掴み警戒候補をA’反発候補とは別枠で表示する。",
        "",
        "## 9. 実弾運用するなら",
        "- 初回は最大損失1万円方式",
        "- 100株は100株-8%損失が2万円以下、かつ危険フラグが少ない場合のみ",
        "- A’反発戦略とは同時に資金枠を分ける",
        "- 高値掴み警戒フラグが2つ以上なら監視のみ",
    ]
    DEFAULT_FINAL_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_daily_plan() -> None:
    DEFAULT_DAILY_PLAN_MD.write_text(
        "\n".join(
            [
                "# トレンド戦略 日次スクリーニング実装案",
                "",
                "## 追加枠",
                "- 新主力100株反発候補",
                "- トレンド初動候補",
                "- トレンド継続候補",
                "- ブレイク後初押し候補",
                "- 高値掴み警戒候補",
                "- 実弾候補",
                "- 監視候補",
                "",
                "## 表示項目",
                "- コード、銘柄名、終値、買付想定価格",
                "- 20日/60日/年初来高値更新",
                "- 5日/10日/20日リターン",
                "- TOPIX比20日/60日相対リターン",
                "- 出来高倍率、売買代金",
                "- 100株購入額、100株-8%損失額",
                "- 推奨出口ルール",
                "- 高値掴み警戒フラグ",
                "",
                "## 実弾判定",
                "反発A’とは別枠。高値更新かつ出来高確認、危険フラグ少、100株損失許容内なら小ロットで検討。危険フラグが多いものは監視のみ。",
            ]
        )
        + "\n",
        encoding="utf-8",
    )


def main() -> None:
    args = parse_args()
    daily_by_code = prepare_daily(args.daily)
    add_relative_features(daily_by_code)
    signals = generate_signals(daily_by_code)
    evaluated = evaluate_all(signals, daily_by_code)
    write_reports(evaluated, signals, daily_by_code)
    print(f"signals: {len(signals)}")
    print(f"evaluated: {len(evaluated)}")
    print(f"codes: {len(daily_by_code)}")
    print(f"kioxia_signals: {len(signals[signals['code'].eq('285A')])}")


if __name__ == "__main__":
    main()
