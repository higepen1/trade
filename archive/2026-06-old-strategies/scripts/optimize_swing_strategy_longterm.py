#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Callable

import pandas as pd

from research_ab_candidates import add_indicators
from search_a_prime_filters_longterm import build_feature_frame, max_consecutive_losses, max_drawdown_pct, profit_factor


DEFAULT_DAILY = Path("data/jp_stocks_daily_yfinance_top500_longterm.csv")
DEFAULT_TRADES = Path("output/a_prime_next_day_validation_longterm.csv")
DEFAULT_INDEX = Path("data/market_indices_yfinance_longterm.csv")
DEFAULT_RESULTS = Path("output/swing_strategy_optimization_longterm.csv")
DEFAULT_REPORT = Path("output/swing_strategy_optimization_longterm.md")
DEFAULT_TOP = Path("output/swing_strategy_top_rules.md")
DEFAULT_EXIT = Path("output/swing_strategy_exit_rule_comparison.md")
DEFAULT_SIZE = Path("output/swing_strategy_position_sizing_comparison.md")
DEFAULT_FINAL = Path("output/swing_strategy_final_recommendation.md")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="A'翌日維持確認を起点に入口・出口条件を長期最適化します。")
    parser.add_argument("--daily", type=Path, default=DEFAULT_DAILY)
    parser.add_argument("--trades", type=Path, default=DEFAULT_TRADES)
    parser.add_argument("--index", type=Path, default=DEFAULT_INDEX)
    parser.add_argument("--results", type=Path, default=DEFAULT_RESULTS)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--top-report", type=Path, default=DEFAULT_TOP)
    parser.add_argument("--exit-report", type=Path, default=DEFAULT_EXIT)
    parser.add_argument("--sizing-report", type=Path, default=DEFAULT_SIZE)
    parser.add_argument("--final-report", type=Path, default=DEFAULT_FINAL)
    return parser.parse_args()


def prepare_daily(daily_path: Path) -> dict[str, pd.DataFrame]:
    daily = pd.read_csv(daily_path, dtype={"code": str}, parse_dates=["date"], low_memory=False)
    out: dict[str, pd.DataFrame] = {}
    for code, raw in daily.groupby("code", sort=False):
        g = add_indicators(raw).sort_values("date").reset_index(drop=True)
        g["prev_low"] = g["low"].shift(1)
        g["ret3_pct"] = g["close"].pct_change(3) * 100
        g["ret5_pct"] = g["close"].pct_change(5) * 100
        g["vol_avg20"] = g["volume"].rolling(20).mean()
        out[str(code)] = g
    return out


def add_extra_features(features: pd.DataFrame, daily_by_code: dict[str, pd.DataFrame]) -> pd.DataFrame:
    rows = []
    for _, trade in features.iterrows():
        g = daily_by_code[str(trade["code"])]
        idx = g.index[g["date"].dt.normalize().eq(pd.Timestamp(trade["buy_date"]).normalize())]
        if len(idx) == 0:
            rows.append({})
            continue
        i = int(idx[0])
        row = g.iloc[i]
        prior = g.iloc[max(0, i - 20) : i + 1]
        rows.append(
            {
                "buy_bullish_candle": bool(row["close"] > row["open"]),
                "close_above_ma5": bool(row["close"] > row["ma5"]) if pd.notna(row["ma5"]) else False,
                "close_above_ma25": bool(row["close"] > row["ma25"]) if pd.notna(row["ma25"]) else False,
                "volume_ge_1_2x": bool(row["volume"] >= row["vol_avg20"] * 1.2) if pd.notna(row["vol_avg20"]) else False,
                "volume_ge_1_5x": bool(row["volume"] >= row["vol_avg20"] * 1.5) if pd.notna(row["vol_avg20"]) else False,
                "had_e_break_before_buy": bool((prior["close"] < float(trade["entry_price"])).any()),
                "recovered_from_middle_ng": bool(trade.get("middle_ok_prev_day") is False),
                "drop_3d_le_minus5": bool(row["ret3_pct"] <= -5) if pd.notna(row["ret3_pct"]) else False,
                "rise_5d_ge_15": bool(row["ret5_pct"] >= 15) if pd.notna(row["ret5_pct"]) else False,
                "high_volatility": bool((prior["high"].max() / prior["low"].min() - 1) * 100 >= 20) if len(prior) else False,
                "avg_volume_low": bool(row["vol_avg20"] < 100_000) if pd.notna(row["vol_avg20"]) else False,
                "value_stock_high": bool(float(trade["buy_price"]) >= 10_000),
                "low_price_stock": bool(float(trade["buy_price"]) < 500),
                "nikkei_above_ma25_and75": bool(trade["nikkei_above_ma25"] and trade["nikkei_above_ma75"]),
                "topix_above_ma25_and75": bool(trade["topix_above_ma25"] and trade["topix_above_ma75"]),
                "nikkei_ret5_positive": bool(trade.get("nikkei_ret5_positive", False)),
                "topix_ret5_positive": bool(trade.get("topix_ret5_positive", False)),
                "nikkei_2pct_above_ma25": bool(trade["nikkei_close"] >= trade["nikkei_ma25"] * 1.02) if pd.notna(trade["nikkei_ma25"]) else False,
                "topix_2pct_above_ma25": bool(trade["topix_close"] >= trade["topix_ma25"] * 1.02) if pd.notna(trade["topix_ma25"]) else False,
            }
        )
    return pd.concat([features.reset_index(drop=True), pd.DataFrame(rows)], axis=1)


def entry_rules() -> list[tuple[str, Callable[[pd.DataFrame], pd.Series]]]:
    return [
        ("ベースA: A’翌日維持確認", lambda d: pd.Series(True, index=d.index)),
        ("ベースB: 両指数25日線上+100株損失2万円以下", lambda d: d["both_above_ma25"] & (d["hundred_max_loss_yen"] <= 20_000)),
        ("ベースC: 株価1000〜2500+100株損失2万円以下", lambda d: d["buy_price"].between(1000, 2500, inclusive="left") & (d["hundred_max_loss_yen"] <= 20_000)),
        ("日経平均25日線上", lambda d: d["nikkei_above_ma25"]),
        ("日経平均75日線上", lambda d: d["nikkei_above_ma75"]),
        ("日経平均25日線上かつ75日線上", lambda d: d["nikkei_above_ma25_and75"]),
        ("TOPIX proxy 25日線上", lambda d: d["topix_above_ma25"]),
        ("TOPIX proxy 75日線上", lambda d: d["topix_above_ma75"]),
        ("両指数25日線上", lambda d: d["both_above_ma25"]),
        ("両指数75日線上", lambda d: d["both_above_ma75"]),
        ("日経平均20日リターンプラス", lambda d: d["nikkei_ret20_positive"]),
        ("TOPIX proxy 20日リターンプラス", lambda d: d["topix_ret20_positive"]),
        ("日経平均5日リターンプラス", lambda d: d["nikkei_ret5_positive"]),
        ("TOPIX proxy 5日リターンプラス", lambda d: d["topix_ret5_positive"]),
        ("日経平均25日線+2%以上", lambda d: d["nikkei_2pct_above_ma25"]),
        ("TOPIX proxy25日線+2%以上", lambda d: d["topix_2pct_above_ma25"]),
        ("株価500〜1500円", lambda d: d["buy_price"].between(500, 1500, inclusive="left")),
        ("株価1000〜2500円", lambda d: d["buy_price"].between(1000, 2500, inclusive="left")),
        ("株価1000〜3000円", lambda d: d["buy_price"].between(1000, 3000, inclusive="left")),
        ("株価1500〜3000円", lambda d: d["buy_price"].between(1500, 3000, inclusive="left")),
        ("株価2000〜4000円", lambda d: d["buy_price"].between(2000, 4000, inclusive="left")),
        ("100株購入額10万〜25万円", lambda d: d["hundred_amount"].between(100_000, 250_000, inclusive="both")),
        ("100株購入額10万〜30万円", lambda d: d["hundred_amount"].between(100_000, 300_000, inclusive="both")),
        ("100株購入額15万〜30万円", lambda d: d["hundred_amount"].between(150_000, 300_000, inclusive="both")),
        ("100株最大損失1万円以下", lambda d: d["hundred_max_loss_yen"] <= 10_000),
        ("100株最大損失1.5万円以下", lambda d: d["hundred_max_loss_yen"] <= 15_000),
        ("100株最大損失2万円以下", lambda d: d["hundred_max_loss_yen"] <= 20_000),
        ("100株最大損失2.5万円以下", lambda d: d["hundred_max_loss_yen"] <= 25_000),
        ("100株最大損失3万円以下", lambda d: d["hundred_max_loss_yen"] <= 30_000),
        ("risk 4〜10", lambda d: d["risk_pct"].between(4, 10, inclusive="left")),
        ("risk 5〜10", lambda d: d["risk_pct"].between(5, 10, inclusive="left")),
        ("risk 6〜10", lambda d: d["risk_pct"].between(6, 10, inclusive="left")),
        ("risk 4〜8", lambda d: d["risk_pct"].between(4, 8, inclusive="left")),
        ("risk 6〜9", lambda d: d["risk_pct"].between(6, 9, inclusive="left")),
        ("risk 7〜10", lambda d: d["risk_pct"].between(7, 10, inclusive="left")),
        ("E価格より1%以上上", lambda d: d["e_premium_pct"] >= 1),
        ("E価格より2%以上上", lambda d: d["e_premium_pct"] >= 2),
        ("E価格より3%以上上", lambda d: d["e_premium_pct"] >= 3),
        ("E価格+5%以上を除外", lambda d: d["e_premium_pct"] < 5),
        ("出来高20日平均以上", lambda d: d["volume_ge_20d_avg"].fillna(False)),
        ("出来高1.2倍以上", lambda d: d["volume_ge_1_2x"].fillna(False)),
        ("出来高1.5倍以上", lambda d: d["volume_ge_1_5x"].fillna(False)),
        ("前日比プラス", lambda d: d["change_positive"].fillna(False)),
        ("確認日陽線", lambda d: d["buy_bullish_candle"].fillna(False)),
        ("終値5日線上", lambda d: d["close_above_ma5"].fillna(False)),
        ("終値25日線上", lambda d: d["close_above_ma25"].fillna(False)),
        ("E価格割れ履歴なし", lambda d: ~d["had_e_break_before_buy"].fillna(False)),
        ("中期NG復帰直後除外", lambda d: ~d["recovered_from_middle_ng"].fillna(False)),
        ("直近3日-5%以上下落除外", lambda d: ~d["drop_3d_le_minus5"].fillna(False)),
        ("直近5日+15%以上急騰除外", lambda d: ~d["rise_5d_ge_15"].fillna(False)),
        ("高ボラ除外", lambda d: ~d["high_volatility"].fillna(False)),
        ("低出来高除外", lambda d: ~d["avg_volume_low"].fillna(False)),
        ("値嵩株除外", lambda d: ~d["value_stock_high"].fillna(False)),
        ("低位株除外", lambda d: ~d["low_price_stock"].fillna(False)),
        ("両指数25日線上+株価1000〜2500", lambda d: d["both_above_ma25"] & d["buy_price"].between(1000, 2500, inclusive="left")),
        ("両指数25日線上+100株損失2万円以下", lambda d: d["both_above_ma25"] & (d["hundred_max_loss_yen"] <= 20_000)),
        ("株価1000〜2500+100株損失2万円以下", lambda d: d["buy_price"].between(1000, 2500, inclusive="left") & (d["hundred_max_loss_yen"] <= 20_000)),
    ]


def exit_rules() -> list[dict[str, object]]:
    rules = []
    for tp in [4, 5, 6, 7, 8, 10, 12]:
        rules.append({"name": f"+{tp}%利確 / -8%損切 / 20日", "tp": tp, "stop_pct": 8, "days": 20, "mode": "fixed"})
    for sp in [4, 5, 6, 7, 8]:
        rules.append({"name": f"+10%利確 / -{sp}%損切 / 20日", "tp": 10, "stop_pct": sp, "days": 20, "mode": "fixed"})
    rules.append({"name": "+10%利確 / 既存損切 / 20日", "tp": 10, "stop_pct": None, "days": 20, "mode": "existing"})
    for days in [5, 10, 15, 20, 30, 40]:
        rules.append({"name": f"+10%利確 / -8%損切 / {days}日", "tp": 10, "stop_pct": 8, "days": days, "mode": "fixed"})
    rules.extend(
        [
            {"name": "E価格終値割れで翌日撤退", "tp": 10, "stop_pct": 8, "days": 20, "mode": "e_close_break"},
            {"name": "中期回復NGで翌日撤退", "tp": 10, "stop_pct": 8, "days": 20, "mode": "middle_ng"},
            {"name": "E割れまたは中期NGで撤退", "tp": 10, "stop_pct": 8, "days": 20, "mode": "e_or_middle"},
            {"name": "+5%到達後建値撤退", "tp": 10, "stop_pct": 8, "days": 20, "mode": "breakeven_after5"},
            {"name": "+5%到達後3%トレーリング", "tp": 10, "stop_pct": 8, "days": 20, "mode": "trail_5_3"},
            {"name": "+7%到達後5%トレーリング", "tp": 12, "stop_pct": 8, "days": 20, "mode": "trail_7_5"},
            {"name": "25日線割れ撤退", "tp": 10, "stop_pct": 8, "days": 20, "mode": "ma25_break"},
            {"name": "5日線割れ撤退", "tp": 10, "stop_pct": 8, "days": 20, "mode": "ma5_break"},
            {"name": "前日安値割れ撤退", "tp": 10, "stop_pct": 8, "days": 20, "mode": "prev_low_break"},
            {"name": "+5%半分利確 残り+10%", "tp": 10, "stop_pct": 8, "days": 20, "mode": "half5_rest10"},
            {"name": "+5%半分利確 残り20日", "tp": 10, "stop_pct": 8, "days": 20, "mode": "half5_rest_timeout"},
            {"name": "+7%半分利確 残り+12%", "tp": 12, "stop_pct": 8, "days": 20, "mode": "half7_rest12"},
            {"name": "+5%半分利確 残り建値撤退", "tp": 10, "stop_pct": 8, "days": 20, "mode": "half5_rest_be"},
        ]
    )
    deduped = []
    seen = set()
    for rule in rules:
        key = str(rule["name"])
        if key in seen:
            continue
        seen.add(key)
        deduped.append(rule)
    return deduped


def evaluate_exit(trade: pd.Series, g: pd.DataFrame, rule: dict[str, object]) -> dict[str, object]:
    idx = g.index[g["date"].dt.normalize().eq(pd.Timestamp(trade["buy_date"]).normalize())]
    if len(idx) == 0:
        return {"confirmed": False}
    i = int(idx[0])
    future = g.iloc[i + 1 : i + 1 + int(rule["days"])].copy()
    if future.empty:
        return {"confirmed": False}
    buy = float(trade["buy_price"])
    tp_pct = float(rule["tp"])
    target = buy * (1 + tp_pct / 100)
    if rule["mode"] == "existing":
        stop = float(trade["stop_price"])
    else:
        stop_pct = float(rule["stop_pct"] or 8)
        stop = max(float(trade["stop_price"]), buy * (1 - stop_pct / 100))
    hit_tp = False
    hit_stop = False
    max_price = buy
    half_done = False
    half_ret = 0.0
    stop_dynamic = stop

    for day, row in enumerate(future.itertuples(index=False), start=1):
        low = float(row.low)
        high = float(row.high)
        close = float(row.close)
        max_price = max(max_price, high)
        mode = str(rule["mode"])
        if mode == "breakeven_after5" and high >= buy * 1.05:
            stop_dynamic = max(stop_dynamic, buy)
        elif mode == "trail_5_3" and high >= buy * 1.05:
            stop_dynamic = max(stop_dynamic, max_price * 0.97)
        elif mode == "trail_7_5" and high >= buy * 1.07:
            stop_dynamic = max(stop_dynamic, max_price * 0.95)
        elif mode == "ma25_break" and pd.notna(row.ma25) and close < float(row.ma25):
            return exit_result(trade, future, day, "ma25_break", close, buy, False, False)
        elif mode == "ma5_break" and pd.notna(row.ma5) and close < float(row.ma5):
            return exit_result(trade, future, day, "ma5_break", close, buy, False, False)
        elif mode == "prev_low_break" and pd.notna(row.prev_low) and close < float(row.prev_low):
            return exit_result(trade, future, day, "prev_low_break", close, buy, False, False)
        elif mode in {"e_close_break", "e_or_middle"} and close < float(trade["entry_price"]):
            return exit_result(trade, future, day, "e_close_break", close, buy, False, False)
        elif mode in {"middle_ng", "e_or_middle"} and not bool(row.middle_recovery_ok):
            return exit_result(trade, future, day, "middle_ng", close, buy, False, False)

        if mode == "half5_rest10" and not half_done and high >= buy * 1.05:
            half_done = True
            half_ret = 2.5
        elif mode == "half5_rest_timeout" and not half_done and high >= buy * 1.05:
            half_done = True
            half_ret = 2.5
        elif mode == "half7_rest12" and not half_done and high >= buy * 1.07:
            half_done = True
            half_ret = 3.5
        elif mode == "half5_rest_be" and not half_done and high >= buy * 1.05:
            half_done = True
            half_ret = 2.5
            stop_dynamic = max(stop_dynamic, buy)

        active_stop = stop_dynamic
        if low <= active_stop:
            hit_stop = True
            ret = (active_stop / buy - 1) * 100
            if half_done:
                ret = half_ret + ret * 0.5
            return exit_result(trade, future, day, "stop", active_stop, buy, False, True, ret)
        active_target = target
        if mode == "half7_rest12":
            active_target = buy * 1.12
        if mode == "half5_rest_timeout":
            active_target = float("inf")
        if high >= active_target:
            hit_tp = True
            ret = tp_pct
            if half_done:
                ret = half_ret + ((active_target / buy - 1) * 100) * 0.5
            return exit_result(trade, future, day, "take_profit", active_target, buy, True, False, ret)

    if len(future) < int(rule["days"]):
        return {"confirmed": False}
    last = future.iloc[-1]
    ret = (float(last["close"]) / buy - 1) * 100
    if half_done:
        ret = half_ret + ret * 0.5
    return exit_result(trade, future, int(rule["days"]), "timeout", float(last["close"]), buy, hit_tp, hit_stop, ret)


def exit_result(trade: pd.Series, future: pd.DataFrame, day: int, reason: str, price: float, buy: float, hit_tp: bool, hit_stop: bool, ret: float | None = None) -> dict[str, object]:
    if ret is None:
        ret = (price / buy - 1) * 100
    max_loss = (float(future["low"].min()) / buy - 1) * 100
    return {
        "confirmed": True,
        "return_pct": round(ret, 4),
        "exit_reason": reason,
        "hit_tp": bool(hit_tp or reason == "take_profit"),
        "hit_stop": bool(hit_stop or reason == "stop"),
        "timeout": reason == "timeout",
        "max_loss_pct": round(max_loss, 4),
    }


def stats(df: pd.DataFrame) -> dict[str, object]:
    if df.empty:
        return empty_stats()
    confirmed = df[df["confirmed"]].copy()
    returns = confirmed["return_pct"].astype(float).tolist()
    by_year = {}
    for year, g in confirmed.groupby("buy_year"):
        rs = g["return_pct"].astype(float)
        by_year[str(int(year))] = {
            "count": len(g),
            "avg": round(float(rs.mean()), 2),
            "plus": round(float((rs > 0).mean() * 100), 2),
            "max_dd": round(max_drawdown_pct(rs.tolist()), 2),
        }
    pf = profit_factor(returns)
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
        "max_dd_pct": round(max_drawdown_pct(returns), 2),
        "pf": round(pf, 2) if pf is not None else "",
        "expectancy_pct": round(float(pd.Series(returns).mean()), 2) if returns else "",
        "yearly": json.dumps(by_year, ensure_ascii=False),
        "year_2022_count": by_year.get("2022", {}).get("count", 0),
        "year_2022_avg_pct": by_year.get("2022", {}).get("avg", ""),
        "year_2022_max_dd_pct": by_year.get("2022", {}).get("max_dd", ""),
        "year_2026_count": by_year.get("2026", {}).get("count", 0),
        "year_2026_avg_pct": by_year.get("2026", {}).get("avg", ""),
        "year_2026_max_dd_pct": by_year.get("2026", {}).get("max_dd", ""),
        "sample_note": "参考" if len(df) < 30 else ("優先" if len(df) >= 50 else "小標本"),
    }


def empty_stats() -> dict[str, object]:
    return {
        "count": 0, "confirmed_count": 0, "avg_return_pct": "", "median_return_pct": "", "plus_rate_pct": "",
        "take_profit_rate_pct": "", "stop_rate_pct": "", "timeout_rate_pct": "", "avg_max_loss_pct": "",
        "median_max_loss_pct": "", "worst10_return_pct": "", "max_consecutive_losses": 0, "max_dd_pct": "",
        "pf": "", "expectancy_pct": "", "yearly": "{}", "year_2022_count": 0, "year_2022_avg_pct": "",
        "year_2022_max_dd_pct": "", "year_2026_count": 0, "year_2026_avg_pct": "", "year_2026_max_dd_pct": "",
        "sample_note": "参考",
    }


def simulate_sizing(df: pd.DataFrame) -> list[dict[str, object]]:
    rows = []
    for scheme in ["100株固定", "10万円固定", "20万円固定", "最大損失1万円", "最大損失2万円"]:
        equity = 1_000_000.0
        peak = equity
        max_dd = 0.0
        pnl_values = []
        skipped = 0
        for _, r in df[df["confirmed"]].sort_values(["buy_date", "code"]).iterrows():
            buy = float(r["buy_price"])
            if scheme == "100株固定":
                shares = 100
            elif scheme == "10万円固定":
                shares = int(100_000 // buy)
            elif scheme == "20万円固定":
                shares = int(200_000 // buy)
            else:
                budget = 10_000 if scheme == "最大損失1万円" else 20_000
                risk_per_share = max(buy - float(r["stop_price"]), 0)
                shares = int(budget // risk_per_share) if risk_per_share else 0
            shares = min(shares, int(equity // buy))
            if shares <= 0:
                skipped += 1
                continue
            pnl = shares * buy * float(r["return_pct"]) / 100
            equity += pnl
            peak = max(peak, equity)
            max_dd = min(max_dd, (equity / peak - 1) * 100)
            pnl_values.append(pnl)
        wins = [x for x in pnl_values if x > 0]
        losses = [x for x in pnl_values if x < 0]
        rows.append({
            "scheme": scheme,
            "final_equity": round(equity, 2),
            "total_return_pct": round((equity / 1_000_000 - 1) * 100, 2),
            "max_dd_pct": round(max_dd, 2),
            "worst_pnl_yen": round(min(pnl_values), 2) if pnl_values else "",
            "max_consecutive_losses": max_consecutive_losses(pnl_values),
            "pf": round(sum(wins) / -sum(losses), 2) if losses else "",
            "trades": len(pnl_values),
            "skipped": skipped,
        })
    return rows


def main() -> None:
    args = parse_args()
    features = build_feature_frame(args.daily, args.trades, args.index)
    daily_by_code = prepare_daily(args.daily)
    features = add_extra_features(features, daily_by_code)
    features["buy_year"] = pd.to_datetime(features["buy_date"]).dt.year
    feature_by_key = {(str(r.code), pd.Timestamp(r.buy_date).date().isoformat()): r for r in features.itertuples(index=False)}
    rows = []
    evaluated_cache: dict[str, pd.DataFrame] = {}
    for erule in exit_rules():
        erows = []
        for _, trade in features.iterrows():
            code = str(trade["code"])
            result = evaluate_exit(trade, daily_by_code[code], erule)
            erows.append({**trade.to_dict(), **result})
        edf = pd.DataFrame(erows)
        evaluated_cache[str(erule["name"])] = edf
        for entry_name, fn in entry_rules():
            sub = edf[fn(edf).fillna(False)].copy()
            row = {"entry_rule": entry_name, "exit_rule": erule["name"], **stats(sub)}
            rows.append(row)
    results = pd.DataFrame(rows)
    args.results.parent.mkdir(parents=True, exist_ok=True)
    results.to_csv(args.results, index=False)
    write_reports(args, results, evaluated_cache)
    print(f"features: {len(features)}")
    print(f"strategies: {len(results)}")
    print(f"results: {args.results}")


def fmt_pct(v: object) -> str:
    if v == "" or pd.isna(v):
        return "-"
    return f"{float(v):.2f}%"


def fmt_num(v: object) -> str:
    if v == "" or pd.isna(v):
        return "-"
    return f"{float(v):.2f}"


def md_table(headers: list[str], rows: list[list[object]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "| " + " | ".join(["---"] * len(headers)) + " |"]
    for row in rows:
        lines.append("| " + " | ".join(str(x).replace("|", "\\|") for x in row) + " |")
    return "\n".join(lines)


def compact(df: pd.DataFrame) -> list[list[object]]:
    out = []
    for _, r in df.iterrows():
        out.append([
            r["entry_rule"], r["exit_rule"], int(r["count"]), int(r["confirmed_count"]),
            fmt_pct(r["avg_return_pct"]), fmt_pct(r["plus_rate_pct"]), fmt_pct(r["take_profit_rate_pct"]),
            fmt_pct(r["stop_rate_pct"]), fmt_pct(r["timeout_rate_pct"]), fmt_pct(r["max_dd_pct"]),
            fmt_num(r["pf"]), r["sample_note"],
        ])
    return out


def write_reports(args: argparse.Namespace, results: pd.DataFrame, evaluated_cache: dict[str, pd.DataFrame]) -> None:
    headers = ["入口", "出口", "件数", "確定", "平均", "プラス率", "利確率", "損切率", "期限率", "最大DD", "PF", "標本"]
    baseline = results[(results["entry_rule"].eq("ベースA: A’翌日維持確認")) & (results["exit_rule"].eq("+10%利確 / -8%損切 / 20日"))]
    eligible = results[(results["count"] >= 50) & (pd.to_numeric(results["pf"], errors="coerce") >= 1.2)].copy()
    eligible = eligible.sort_values(["pf", "max_dd_pct", "count"], ascending=[False, False, False])
    simple = eligible[~eligible["entry_rule"].str.contains("出来高1.5|日経平均25日線上かつ75|TOPIX proxy25日線\\+2|日経平均25日線\\+2", regex=True)]
    exit_only = results[results["entry_rule"].eq("ベースA: A’翌日維持確認")].sort_values(["pf", "max_dd_pct"], ascending=[False, False])
    hundred = results[(results["count"] >= 50) & (results["entry_rule"].str.contains("100株|株価"))].sort_values(["pf", "max_dd_pct"], ascending=[False, False])

    args.report.write_text("\n".join([
        "# 日本株スイング戦略 長期最適化",
        "",
        "## ベース戦略",
        md_table(headers, compact(baseline)),
        "",
        "## 上位候補",
        md_table(headers, compact(eligible.head(30))),
        "",
        "## 実運用で説明しやすい候補",
        md_table(headers, compact(simple.head(20))),
        "",
        "## 注意",
        "- TOPIXは1306.T proxyを使用。",
        "- 件数30未満は参考、50件以上を優先。",
    ]) + "\n", encoding="utf-8")

    args.top_report.write_text("\n".join([
        "# Swing Strategy Top Rules",
        "",
        md_table(headers, compact(eligible.head(25))),
        "",
        "## 2022年・2026年確認",
        *[f"- {r.entry_rule} / {r.exit_rule}: 2022平均 {fmt_pct(r.year_2022_avg_pct)}, 2026平均 {fmt_pct(r.year_2026_avg_pct)}, yearly `{r.yearly}`" for _, r in eligible.head(10).iterrows()],
    ]) + "\n", encoding="utf-8")

    args.exit_report.write_text("\n".join([
        "# 出口ルール比較",
        "",
        md_table(headers, compact(exit_only.head(35))),
        "",
        "## 観察",
        "- +10%固定が最適とは限らず、短い利確や早期撤退系はPF/DDを改善するかを確認する。",
    ]) + "\n", encoding="utf-8")

    args.sizing_report.write_text("\n".join([
        "# ロット別資金シミュレーション",
        "",
        "## 上位5ルール",
        *sizing_sections(eligible.head(5), evaluated_cache),
    ]) + "\n", encoding="utf-8")

    rec = simple.head(1)
    final_lines = [
        "# 最終推奨",
        "",
        "## 1. ベース戦略の限界",
        "A’翌日維持確認単体は長期では期待値が控えめで、DDが大きい。",
        "",
        "## 2. 改善された入口・出口",
    ]
    if not rec.empty:
        r = rec.iloc[0]
        final_lines.extend([
            f"- 推奨候補: {r.entry_rule} / {r.exit_rule}",
            f"- 件数: {int(r['count'])}, 平均: {fmt_pct(r.avg_return_pct)}, PF: {fmt_num(r.pf)}, 最大DD: {fmt_pct(r.max_dd_pct)}",
            f"- 2022年平均: {fmt_pct(r.year_2022_avg_pct)}, 2026年平均: {fmt_pct(r.year_2026_avg_pct)}",
        ])
    final_lines.extend([
        "",
        "## 3. 100株運用",
        "100株固定は最大DD20%以内を目安にし、条件未達なら10万円固定または最大損失1万円方式を優先。",
        "",
        "## 4. 3769保有判断への影響",
        "既存保有は個別のE価格維持・利確目標・損切りで管理し、この最適化は新規エントリー条件の改善に使う。",
        "",
        "## 5. 日次スクリーニング追加項目",
        "- 100株最大損失額",
        "- 両指数25日線上",
        "- 株価帯",
        "- E価格からの乖離",
        "- 推奨ロット方式",
    ])
    args.final_report.write_text("\n".join(final_lines) + "\n", encoding="utf-8")


def sizing_sections(top: pd.DataFrame, evaluated_cache: dict[str, pd.DataFrame]) -> list[str]:
    lines: list[str] = []
    for _, r in top.iterrows():
        edf = evaluated_cache[str(r.exit_rule)]
        mask = next(fn(edf).fillna(False) for name, fn in entry_rules() if name == r.entry_rule)
        sub = edf[mask].copy()
        sim = simulate_sizing(sub)
        lines.extend([
            f"### {r.entry_rule} / {r.exit_rule}",
            "",
            md_table(
                ["方式", "最終資産", "総リターン", "最大DD", "最大損失", "最大連敗", "PF", "取引数", "スキップ"],
                [[s["scheme"], f"{s['final_equity']:,.0f}円", fmt_pct(s["total_return_pct"]), fmt_pct(s["max_dd_pct"]), f"{s['worst_pnl_yen']:,.0f}円" if s["worst_pnl_yen"] != "" else "-", s["max_consecutive_losses"], s["pf"], s["trades"], s["skipped"]] for s in sim],
            ),
            "",
        ])
    return lines


if __name__ == "__main__":
    main()
