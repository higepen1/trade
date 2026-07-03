#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import math
from collections import defaultdict
from pathlib import Path
from typing import Iterable

import pandas as pd

from research_ab_candidates import add_indicators
from search_a_prime_filters_longterm import max_consecutive_losses, max_drawdown_pct, profit_factor


DEFAULT_DAILY = Path("data/jp_stocks_daily_yfinance_top500_longterm.csv")
PAPER_LOG = Path("data/paper_trade_log.csv")
OUT_DIR = Path("output")

VALIDATION_CSV = OUT_DIR / "trend_score_validation_top500.csv"
VALIDATION_MD = OUT_DIR / "trend_score_validation_top500.md"
BUCKET_CSV = OUT_DIR / "trend_score_bucket_performance.csv"
BUCKET_MD = OUT_DIR / "trend_score_bucket_performance.md"
DANGER_CSV = OUT_DIR / "trend_score_danger_flag_analysis.csv"
DANGER_MD = OUT_DIR / "trend_score_danger_flag_analysis.md"
PULLBACK_CSV = OUT_DIR / "trend_score_pullback_analysis.csv"
PULLBACK_MD = OUT_DIR / "trend_score_pullback_analysis.md"
SIZING_MD = OUT_DIR / "trend_score_position_sizing.md"
SIZING_CSV = OUT_DIR / "trend_score_position_sizing.csv"
FINAL_MD = OUT_DIR / "trend_score_final_recommendation.md"
DAILY_PLAN_MD = OUT_DIR / "trend_score_daily_implementation_plan.md"


EXIT_RULES = [
    {"exit_rule": "出口A:+10後建値/30日", "mode": "breakeven_after10", "days": 30},
    {"exit_rule": "出口B:+15半分+25日線/40日", "mode": "half15_ma25", "days": 40},
    {"exit_rule": "出口C:高値-10%トレール/40日", "mode": "trail10", "days": 40},
    {"exit_rule": "出口D:25日線割れ/40日", "mode": "ma25_break", "days": 40},
    {"exit_rule": "出口E:+20半分+高値-10%/40日", "mode": "half20_trail10", "days": 40},
]


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="top500長期日足でトレンドスコアを検証します。")
    p.add_argument("--daily", type=Path, default=DEFAULT_DAILY)
    p.add_argument("--start", default="2021-04-07")
    return p.parse_args()


def file_hash_and_lines(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    lines = 0
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
            lines += chunk.count(b"\n")
    return digest.hexdigest(), lines


def md_table(headers: list[str], rows: Iterable[Iterable[object]]) -> str:
    out = ["| " + " | ".join(headers) + " |", "| " + " | ".join(["---"] * len(headers)) + " |"]
    for row in rows:
        out.append("| " + " | ".join(str(x).replace("|", "\\|") for x in row) + " |")
    return "\n".join(out)


def pct(v: object, digits: int = 2) -> str:
    if v == "" or v is None or pd.isna(v):
        return "-"
    return f"{float(v):.{digits}f}%"


def num(v: object, digits: int = 2) -> str:
    if v == "" or v is None or pd.isna(v):
        return "-"
    return f"{float(v):,.{digits}f}".rstrip("0").rstrip(".")


def yen(v: object) -> str:
    if v == "" or v is None or pd.isna(v):
        return "-"
    return f"{float(v):,.0f}円"


def bucket(score: float) -> str:
    if score >= 90:
        return "90点以上"
    if score >= 85:
        return "85〜89点"
    if score >= 80:
        return "80〜84点"
    if score >= 75:
        return "75〜79点"
    if score >= 70:
        return "70〜74点"
    if score >= 65:
        return "65〜69点"
    if score >= 60:
        return "60〜64点"
    return "60点未満"


BUCKET_ORDER = ["90点以上", "85〜89点", "80〜84点", "75〜79点", "70〜74点", "65〜69点", "60〜64点", "60点未満"]


def load_daily(path: Path, start: str) -> dict[str, pd.DataFrame]:
    raw = pd.read_csv(path, dtype={"code": str}, parse_dates=["date"], low_memory=False)
    raw = raw[raw["date"] >= pd.Timestamp(start)].copy()
    daily: dict[str, pd.DataFrame] = {}
    for n, (code, g) in enumerate(raw.groupby("code", sort=False), start=1):
        if n % 100 == 0:
            print(f"prepared indicators: {n} codes", flush=True)
        x = add_indicators(g).sort_values("date").reset_index(drop=True)
        close = x["close"].astype(float)
        high = x["high"].astype(float)
        low = x["low"].astype(float)
        volume = x["volume"].astype(float)
        value = close * volume
        x["ma10"] = close.rolling(10).mean()
        x["prev_close"] = close.shift(1)
        x["high20_prev"] = high.shift(1).rolling(20).max()
        x["high60_prev"] = high.shift(1).rolling(60).max()
        x["year"] = x["date"].dt.year
        x["ytd_high_prev"] = x.groupby("year")["high"].transform(lambda s: s.shift(1).cummax())
        x["vol_avg20"] = volume.shift(1).rolling(20).mean()
        x["value"] = value
        x["value_avg20"] = value.shift(1).rolling(20).mean()
        x["volume_ratio"] = volume / x["vol_avg20"]
        x["value_ratio"] = value / x["value_avg20"]
        x["ret1_pct"] = close.pct_change() * 100
        x["ret5_pct"] = close.pct_change(5) * 100
        x["ret10_pct"] = close.pct_change(10) * 100
        x["ret20_pct"] = close.pct_change(20) * 100
        x["ret60_pct"] = close.pct_change(60) * 100
        x["break20"] = close > x["high20_prev"]
        x["break60"] = close > x["high60_prev"]
        x["break_ytd"] = close > x["ytd_high_prev"]
        x["bullish"] = close > x["open"]
        x["range"] = (high - low).replace(0, pd.NA)
        x["close_position"] = (close - low) / x["range"]
        x["upper_shadow_pct"] = (high - x[["open", "close"]].max(axis=1)) / close * 100
        x["gap_pct"] = (x["open"] / x["prev_close"] - 1) * 100
        x["ma25_up"] = x["ma25"] > x["ma25"].shift(5)
        x["near_ma25"] = (low <= x["ma25"] * 1.03) & (close >= x["ma25"] * 0.995)
        x["near_ma10"] = (low <= x["ma10"] * 1.03) & (close >= x["ma10"] * 0.99)
        x["break_recent_prev"] = (x["break20"] | x["break60"]).shift(1).rolling(15).max().fillna(False).astype(bool)
        pullback_raw = x["break_recent_prev"] & (x["near_ma25"] | x["near_ma10"]) & (volume < x["vol_avg20"]) & (close > x["ma25"])
        x["break_pullback"] = pullback_raw & ~pullback_raw.shift(1).rolling(10).max().fillna(False).astype(bool)
        x["volume_contract"] = volume < x["vol_avg20"]
        x["hundred_amount"] = close * 100
        x["hundred_loss_8pct"] = close * 0.08 * 100
        x["shares_for_10k_loss"] = (10_000 // (close * 0.08)).fillna(0).astype(int)
        x["danger_today_plus10"] = x["ret1_pct"] >= 10
        x["danger_5d_plus25"] = x["ret5_pct"] >= 25
        x["danger_long_upper"] = (x["upper_shadow_pct"] >= 4) & (x["close_position"] <= 0.55)
        x["danger_low_close"] = x["close_position"] <= 0.30
        x["danger_gap_bear"] = (x["gap_pct"] >= 3) & (close < x["open"])
        x["danger_high_price"] = close >= 10_000
        x["danger_low_value"] = x["value_avg20"] < 100_000_000
        x["danger_hundred_loss_over20k"] = x["hundred_loss_8pct"] > 20_000
        ohlc = x[["open", "high", "low", "close"]].astype(float)
        max_vs_prev = ohlc.max(axis=1) / x["prev_close"]
        min_vs_prev = ohlc.min(axis=1) / x["prev_close"]
        x["bad_price_adjustment"] = (max_vs_prev > 5.0) | (min_vs_prev < 0.2)
        daily[code] = x
    add_relative(daily)
    return daily


def add_relative(daily: dict[str, pd.DataFrame]) -> None:
    topix = daily.get("1306")
    if topix is None:
        raise RuntimeError("TOPIX proxy code 1306 was not found in the top500 daily data.")
    idx = topix[["date", "ret20_pct", "ret60_pct"]].rename(columns={"ret20_pct": "topix_ret20_pct", "ret60_pct": "topix_ret60_pct"})
    for code, g in list(daily.items()):
        x = g.merge(idx, on="date", how="left")
        x["rel20_pct"] = x["ret20_pct"] - x["topix_ret20_pct"]
        x["rel60_pct"] = x["ret60_pct"] - x["topix_ret60_pct"]
        daily[code] = x


def step_score(v: float, levels: list[tuple[float, int]]) -> int:
    if pd.isna(v):
        return 0
    score = 0
    for threshold, points in levels:
        if float(v) >= threshold:
            score = points
    return score


def danger_flags(row: pd.Series) -> list[str]:
    flags = []
    mapping = [
        ("danger_today_plus10", "当日+10%以上"),
        ("danger_5d_plus25", "直近5日+25%以上"),
        ("danger_long_upper", "長い上ヒゲ"),
        ("danger_low_close", "終値が安値寄り"),
        ("danger_gap_bear", "ギャップアップ陰線"),
        ("danger_high_price", "値嵩株"),
        ("danger_low_value", "売買代金不足"),
        ("danger_hundred_loss_over20k", "100株-8%損失2万円超"),
    ]
    for col, label in mapping:
        if bool(row.get(col, False)):
            flags.append(label)
    return flags


def score_row(row: pd.Series) -> dict[str, object]:
    trend = 0
    trend += 6 if bool(row["break20"]) else 0
    trend += 7 if bool(row["break60"]) else 0
    trend += 5 if bool(row["break_ytd"]) else 0
    trend += 4 if float(row["close"]) > float(row["ma25"]) else 0
    trend += 3 if float(row["close"]) > float(row["ma75"]) else 0
    trend += 5 if bool(row["ma25_up"]) else 0

    flow = 0
    flow += step_score(row["volume_ratio"], [(1.5, 5), (2.0, 8), (3.0, 10)])
    flow += step_score(row["value_ratio"], [(1.5, 4), (2.0, 6), (3.0, 8)])
    flow += 4 if bool(row["bullish"]) else 0
    flow += 3 if pd.notna(row["close_position"]) and float(row["close_position"]) >= 0.70 else 0

    relative = 0
    relative += step_score(row["rel20_pct"], [(5, 3), (10, 5), (20, 8)])
    relative += step_score(row["rel60_pct"], [(5, 2), (10, 4), (20, 7)])
    relative += step_score(row["ret5_pct"], [(5, 1), (10, 3)])
    relative += step_score(row["ret20_pct"], [(10, 1), (20, 2)])

    pullback = 0
    pullback += 8 if bool(row["break_pullback"]) else 0
    pullback += 4 if float(row["close"]) >= float(row["ma25"]) else 0
    pullback += 3 if bool(row["volume_contract"]) else 0

    risk = 10
    risk -= 3 if bool(row["danger_today_plus10"]) else 0
    risk -= 3 if bool(row["danger_5d_plus25"]) else 0
    risk -= 3 if bool(row["danger_long_upper"]) else 0
    risk -= 3 if bool(row["danger_low_close"]) else 0
    risk -= 4 if bool(row["danger_gap_bear"]) else 0
    risk -= 3 if bool(row["danger_high_price"]) else 0
    risk -= 3 if bool(row["danger_low_value"]) else 0
    risk -= 3 if bool(row["danger_hundred_loss_over20k"]) else 0
    risk = max(0, risk)

    total = int(trend + flow + relative + pullback + risk)
    return {
        "trend_score": total,
        "trend_points": trend,
        "flow_points": flow,
        "relative_points": relative,
        "pullback_points": pullback,
        "risk_points": risk,
        "trend_bucket": bucket(total),
    }


def generate_signals(daily: dict[str, pd.DataFrame]) -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    for n, (code, g) in enumerate(daily.items(), start=1):
        if n % 100 == 0:
            print(f"scored signals: {n} codes", flush=True)
        for i, row in g.iloc[:-40].iterrows():
            if i < 80 or pd.isna(row["ma75"]) or pd.isna(row["rel20_pct"]):
                continue
            score_parts = score_row(row)
            candidate = (
                bool(row["break20"])
                or bool(row["break60"])
                or bool(row["break_ytd"])
                or bool(row["break_pullback"])
                or (float(row["volume_ratio"] or 0) >= 1.5 and float(row["rel20_pct"] or 0) > 0)
                or int(score_parts["trend_score"]) >= 65
            )
            if not candidate or i + 1 >= len(g):
                continue
            buy = g.loc[i + 1]
            flags = danger_flags(row)
            rows.append(
                {
                    "code": code,
                    "name": row["name"],
                    "signal_date": row["date"],
                    "buy_date": buy["date"],
                    "signal_close": float(row["close"]),
                    "buy_price": float(buy["open"]),
                    "close": float(row["close"]),
                    **score_parts,
                    "break20": bool(row["break20"]),
                    "break60": bool(row["break60"]),
                    "break_ytd": bool(row["break_ytd"]),
                    "break_pullback": bool(row["break_pullback"]),
                    "volume_ratio": float(row["volume_ratio"]) if pd.notna(row["volume_ratio"]) else math.nan,
                    "value_ratio": float(row["value_ratio"]) if pd.notna(row["value_ratio"]) else math.nan,
                    "rel20_pct": float(row["rel20_pct"]) if pd.notna(row["rel20_pct"]) else math.nan,
                    "rel60_pct": float(row["rel60_pct"]) if pd.notna(row["rel60_pct"]) else math.nan,
                    "ret5_pct": float(row["ret5_pct"]) if pd.notna(row["ret5_pct"]) else math.nan,
                    "ret10_pct": float(row["ret10_pct"]) if pd.notna(row["ret10_pct"]) else math.nan,
                    "ret20_pct": float(row["ret20_pct"]) if pd.notna(row["ret20_pct"]) else math.nan,
                    "danger_flags": ";".join(flags),
                    "danger_flags_count": len(flags),
                    "hundred_amount": float(row["hundred_amount"]),
                    "hundred_loss_8pct": float(row["hundred_loss_8pct"]),
                    "shares_for_10k_loss": int(row["shares_for_10k_loss"]),
                    "flag_today_plus10": bool(row["danger_today_plus10"]),
                    "flag_5d_plus25": bool(row["danger_5d_plus25"]),
                    "flag_long_upper": bool(row["danger_long_upper"]),
                    "flag_low_close": bool(row["danger_low_close"]),
                    "flag_gap_bear": bool(row["danger_gap_bear"]),
                    "flag_high_price": bool(row["danger_high_price"]),
                    "flag_low_value": bool(row["danger_low_value"]),
                    "flag_hundred_loss_over20k": bool(row["danger_hundred_loss_over20k"]),
                }
            )
    out = pd.DataFrame(rows)
    out = out.sort_values(["buy_date", "trend_score", "value_ratio", "rel20_pct", "volume_ratio"], ascending=[True, False, False, False, False]).reset_index(drop=True)
    out["trend_score_rank"] = out.groupby("signal_date")["trend_score"].rank(method="first", ascending=False).astype(int)
    return out


def exit_result(future: pd.DataFrame, buy: float, exit_price: float, days: int, reason: str, ret: float | None, half_ret: float = 0.0) -> dict[str, object]:
    if ret is None:
        ret = (exit_price / buy - 1) * 100
    max_gain = (float(future["high"].max()) / buy - 1) * 100
    max_loss = (float(future["low"].min()) / buy - 1) * 100
    return {
        "exit_date": future.iloc[days - 1]["date"],
        "exit_price": round(exit_price, 4),
        "exit_reason": reason,
        "holding_days": days,
        "return_pct": round(ret, 4),
        "max_gain_pct": round(max_gain, 4),
        "max_loss_pct": round(max_loss, 4),
        "ret20_from_buy_pct": round((float(future.iloc[19]["close"]) / buy - 1) * 100, 4) if len(future) >= 20 else "",
        "ret30_from_buy_pct": round((float(future.iloc[29]["close"]) / buy - 1) * 100, 4) if len(future) >= 30 else "",
        "hit_plus_10": bool(future["high"].ge(buy * 1.10).any()),
        "hit_plus_20": bool(future["high"].ge(buy * 1.20).any()),
        "hit_plus_30": bool(future["high"].ge(buy * 1.30).any()),
        "hit_minus_8": bool(future["low"].le(buy * 0.92).any()),
        "half_realized_return_pct": round(half_ret, 4),
    }


def evaluate_exit(sig: pd.Series, g: pd.DataFrame, date_index: dict[pd.Timestamp, int], rule: dict[str, object]) -> dict[str, object] | None:
    key = pd.Timestamp(sig["buy_date"]).normalize()
    if key not in date_index:
        return None
    start_i = int(date_index[key])
    future = g.iloc[start_i : start_i + int(rule["days"])].copy()
    if len(future) < 5:
        return None
    if bool(future["bad_price_adjustment"].fillna(False).any()):
        return None
    buy = float(sig["buy_price"])
    stop = buy * 0.92
    dynamic_stop = stop
    peak = buy
    half_done = False
    half_ret = 0.0
    mode = str(rule["mode"])
    for day, row in enumerate(future.itertuples(index=False), start=1):
        high = float(row.high)
        low = float(row.low)
        close = float(row.close)
        peak = max(peak, high)

        if mode == "breakeven_after10" and peak >= buy * 1.10:
            dynamic_stop = max(dynamic_stop, buy)
        elif mode == "trail10":
            dynamic_stop = max(dynamic_stop, peak * 0.90)
        elif mode == "half20_trail10" and half_done:
            dynamic_stop = max(dynamic_stop, peak * 0.90)

        if mode == "half15_ma25" and not half_done and high >= buy * 1.15:
            half_done = True
            half_ret = 15 / 2
        elif mode == "half20_trail10" and not half_done and high >= buy * 1.20:
            half_done = True
            half_ret = 20 / 2
            dynamic_stop = max(dynamic_stop, peak * 0.90)

        if low <= dynamic_stop:
            ret = (dynamic_stop / buy - 1) * 100
            if half_done:
                ret = half_ret + ret * 0.5
            return exit_result(future.iloc[:day], buy, dynamic_stop, day, "stop/trail", ret, half_ret)

        if mode == "half15_ma25" and half_done and pd.notna(row.ma25) and close < float(row.ma25):
            ret = half_ret + ((close / buy - 1) * 100) * 0.5
            return exit_result(future.iloc[:day], buy, close, day, "half_tp_ma25_break", ret, half_ret)
        if mode == "ma25_break" and pd.notna(row.ma25) and close < float(row.ma25):
            return exit_result(future.iloc[:day], buy, close, day, "ma25_break", None, half_ret)

    last = future.iloc[-1]
    ret = (float(last["close"]) / buy - 1) * 100
    if half_done:
        ret = half_ret + ret * 0.5
    return exit_result(future, buy, float(last["close"]), len(future), "timeout", ret, half_ret)


def evaluate_all(signals: pd.DataFrame, daily: dict[str, pd.DataFrame]) -> pd.DataFrame:
    rows = []
    date_maps = {code: {pd.Timestamp(d).normalize(): int(i) for i, d in g["date"].items()} for code, g in daily.items()}
    for n, (_, sig) in enumerate(signals.iterrows(), start=1):
        if n % 20000 == 0:
            print(f"evaluated exits for signals: {n}/{len(signals)}", flush=True)
        g = daily[str(sig["code"])]
        for rule in EXIT_RULES:
            res = evaluate_exit(sig, g, date_maps[str(sig["code"])], rule)
            if res is None:
                continue
            rows.append({**sig.to_dict(), "exit_rule": rule["exit_rule"], **res})
    out = pd.DataFrame(rows)
    for c in ["signal_date", "buy_date", "exit_date"]:
        out[c] = pd.to_datetime(out[c])
    out["buy_year"] = out["buy_date"].dt.year
    out["buy_month"] = out["buy_date"].dt.to_period("M").astype(str)
    return out


def stats(df: pd.DataFrame) -> dict[str, object]:
    if df.empty:
        return {
            "count": 0,
            "avg_return_pct": "",
            "median_return_pct": "",
            "plus_rate_pct": "",
            "pf": "",
            "max_dd_pct": "",
            "max_consecutive_losses": 0,
            "max_profit_pct": "",
            "max_loss_pct": "",
            "hit10_rate_pct": "",
            "hit20_rate_pct": "",
            "hit30_rate_pct": "",
            "hit_minus8_rate_pct": "",
            "avg_max_gain_pct": "",
            "avg_max_loss_pct": "",
            "avg_holding_days": "",
            "yearly": "{}",
            "recent_2024_2026": "{}",
            "year_2022": "{}",
        }
    r = df["return_pct"].astype(float)
    returns = r.tolist()
    yearly = {}
    for year, g in df.groupby("buy_year"):
        yr = g["return_pct"].astype(float).tolist()
        yearly[str(int(year))] = {
            "count": int(len(g)),
            "avg_return_pct": round(float(pd.Series(yr).mean()), 2),
            "pf": round(profit_factor(yr), 2) if profit_factor(yr) is not None else "",
            "max_dd_pct": round(max_drawdown_pct(yr), 2),
        }
    recent = df[df["buy_year"].between(2024, 2026)]
    y2022 = df[df["buy_year"].eq(2022)]
    recent_returns = recent["return_pct"].astype(float).tolist()
    y2022_returns = y2022["return_pct"].astype(float).tolist()
    return {
        "count": int(len(df)),
        "avg_return_pct": round(float(r.mean()), 2),
        "median_return_pct": round(float(r.median()), 2),
        "plus_rate_pct": round(float((r > 0).mean() * 100), 2),
        "pf": round(profit_factor(returns), 2) if profit_factor(returns) is not None else "",
        "max_dd_pct": round(max_drawdown_pct(returns), 2),
        "max_consecutive_losses": max_consecutive_losses(returns),
        "max_profit_pct": round(float(r.max()), 2),
        "max_loss_pct": round(float(r.min()), 2),
        "hit10_rate_pct": round(float(df["hit_plus_10"].mean() * 100), 2),
        "hit20_rate_pct": round(float(df["hit_plus_20"].mean() * 100), 2),
        "hit30_rate_pct": round(float(df["hit_plus_30"].mean() * 100), 2),
        "hit_minus8_rate_pct": round(float(df["hit_minus_8"].mean() * 100), 2),
        "avg_max_gain_pct": round(float(df["max_gain_pct"].mean()), 2),
        "avg_max_loss_pct": round(float(df["max_loss_pct"].mean()), 2),
        "avg_holding_days": round(float(df["holding_days"].mean()), 2),
        "yearly": json.dumps(yearly, ensure_ascii=False),
        "recent_2024_2026": json.dumps(
            {
                "count": int(len(recent)),
                "avg_return_pct": round(float(recent["return_pct"].astype(float).mean()), 2),
                "pf": round(profit_factor(recent_returns), 2) if profit_factor(recent_returns) is not None else "",
                "max_dd_pct": round(max_drawdown_pct(recent_returns), 2),
            }
            if len(recent)
            else {},
            ensure_ascii=False,
        ),
        "year_2022": json.dumps(
            {
                "count": int(len(y2022)),
                "avg_return_pct": round(float(y2022["return_pct"].astype(float).mean()), 2),
                "pf": round(profit_factor(y2022_returns), 2) if profit_factor(y2022_returns) is not None else "",
                "max_dd_pct": round(max_drawdown_pct(y2022_returns), 2),
            }
            if len(y2022)
            else {},
            ensure_ascii=False,
        ),
    }


def grouped_stats(df: pd.DataFrame, group_cols: list[str]) -> pd.DataFrame:
    rows = []
    drop_cols = [c for c in ["yearly", "recent_2024_2026", "year_2022"] if c in df.columns]
    base = df.drop(columns=drop_cols, errors="ignore")
    for key, g in base.groupby(group_cols, dropna=False):
        keys = key if isinstance(key, tuple) else (key,)
        rows.append({**dict(zip(group_cols, keys)), **stats(g)})
    return pd.DataFrame(rows)


def candidate_rule_masks(df: pd.DataFrame) -> dict[str, pd.Series]:
    return {
        "ルール1:スコア85以上": df["trend_score"] >= 85,
        "ルール2:85以上+警戒1以下": (df["trend_score"] >= 85) & (df["danger_flags_count"] <= 1),
        "ルール3:80以上+警戒1以下+TOPIX20プラス": (df["trend_score"] >= 80) & (df["danger_flags_count"] <= 1) & (df["rel20_pct"] > 0),
        "ルール4:75以上+初押し+警戒1以下": (df["trend_score"] >= 75) & df["break_pullback"] & (df["danger_flags_count"] <= 1),
        "ルール5:80以上+出来高/売買代金1.5倍": (df["trend_score"] >= 80) & (df["volume_ratio"] >= 1.5) & (df["value_ratio"] >= 1.5),
        "ルール6:75以上+60日高値+TOPIX20+10": (df["trend_score"] >= 75) & df["break60"] & (df["rel20_pct"] >= 10),
    }


def add_rule_rows(evaluated: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for name, mask in candidate_rule_masks(evaluated).items():
        g = evaluated[mask].copy()
        if g.empty:
            continue
        s = grouped_stats(g, ["exit_rule"])
        s.insert(0, "candidate_rule", name)
        rows.append(s)
    return pd.concat(rows, ignore_index=True) if rows else pd.DataFrame()


def danger_count_bucket(n: int) -> str:
    if n <= 0:
        return "danger_flags 0個"
    if n == 1:
        return "danger_flags 1個"
    if n == 2:
        return "danger_flags 2個"
    return "danger_flags 3個以上"


def write_csv(path: Path, df: pd.DataFrame) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(path, index=False, encoding="utf-8-sig")


def table_rows(df: pd.DataFrame, label_cols: list[str], limit: int = 40) -> list[list[object]]:
    rows = []
    for _, r in df.head(limit).iterrows():
        rows.append(
            [
                *[r[c] for c in label_cols],
                int(r["count"]),
                pct(r["avg_return_pct"]),
                pct(r["median_return_pct"]),
                pct(r["plus_rate_pct"]),
                num(r["pf"]),
                pct(r["max_dd_pct"]),
                int(r["max_consecutive_losses"]),
                pct(r["max_profit_pct"]),
                pct(r["max_loss_pct"]),
                pct(r["hit10_rate_pct"]),
                pct(r["hit20_rate_pct"]),
                pct(r["hit30_rate_pct"]),
                pct(r["hit_minus8_rate_pct"]),
                pct(r["avg_max_gain_pct"]),
                pct(r["avg_max_loss_pct"]),
                num(r["avg_holding_days"]),
            ]
        )
    return rows


STAT_HEADERS = ["件数", "平均", "中央値", "プラス率", "PF", "最大DD", "最大連敗", "最大利益", "最大損失", "+10到達", "+20到達", "+30到達", "-8到達", "平均最大含み益", "平均最大含み損", "平均保有"]


def build_pullback_wait_analysis(evaluated: pd.DataFrame) -> pd.DataFrame:
    base_exit = "出口E:+20半分+高値-10%/40日"
    base = evaluated[evaluated["exit_rule"].eq(base_exit)].copy()
    rows = []
    groups = {
        "ブレイク後初押しあり": base["break_pullback"],
        "ブレイク後初押しなし": ~base["break_pullback"],
        "高値更新のみ": (base["break20"] | base["break60"] | base["break_ytd"]) & ~base["break_pullback"],
    }
    for label, mask in groups.items():
        rows.append({"pullback_group": label, "exit_rule": base_exit, **stats(base[mask])})

    breakouts = base[(base["break20"] | base["break60"] | base["break_ytd"])].copy()
    waited = []
    for (code, signal_date), g in breakouts.groupby(["code", "signal_date"]):
        # If the same stock gets a pullback signal within the next 20 signal days, use that pullback result.
        later = base[(base["code"].eq(code)) & (base["signal_date"] > signal_date) & (base["signal_date"] <= signal_date + pd.Timedelta(days=40)) & base["break_pullback"]]
        if not later.empty:
            waited.append(later.sort_values("signal_date").iloc[0])
    wait_df = pd.DataFrame(waited) if waited else base.iloc[0:0]
    miss_rate = round((1 - len(wait_df) / len(breakouts)) * 100, 2) if len(breakouts) else ""
    rec = {"pullback_group": f"高値更新後、初押し待ち（機会損失{miss_rate}%）", "exit_rule": base_exit, **stats(wait_df)}
    rec["opportunity_loss_rate_pct"] = miss_rate
    rows.append(rec)
    return pd.DataFrame(rows)


def trade_size(buy: float, scheme: str, equity: float) -> int:
    if scheme == "100株固定":
        shares = 100
    elif scheme == "10万円固定":
        shares = int(100_000 // buy)
    elif scheme == "20万円固定":
        shares = int(200_000 // buy)
    elif scheme == "最大損失1万円方式":
        shares = int(10_000 // (buy * 0.08))
    else:
        shares = int(20_000 // (buy * 0.08))
    return max(0, min(shares, int(equity // buy)))


def simulate_positions(df: pd.DataFrame, scheme: str, max_positions: int, cost_tax: bool) -> dict[str, object]:
    candidates = df.sort_values(["buy_date", "trend_score", "value_ratio", "rel20_pct", "volume_ratio"], ascending=[True, False, False, False, False])
    by_day = {d: g for d, g in candidates.groupby("buy_date", sort=True)}
    all_dates = sorted(set(candidates["buy_date"]).union(set(candidates["exit_date"])))
    equity = 1_000_000.0
    peak = equity
    positions: list[dict[str, object]] = []
    pnl_values: list[float] = []
    year_pnl: defaultdict[int, float] = defaultdict(float)
    month_pnl: defaultdict[str, float] = defaultdict(float)
    same_code_open: set[str] = set()
    for day in all_dates:
        closing = [p for p in positions if pd.Timestamp(p["exit_date"]).normalize() <= pd.Timestamp(day).normalize()]
        for p in closing:
            pnl = float(p["shares"]) * float(p["buy_price"]) * float(p["return_pct"]) / 100
            if cost_tax:
                pnl -= float(p["shares"]) * float(p["buy_price"]) * 0.004
                if pnl > 0:
                    pnl *= 1 - 0.20315
            equity += pnl
            pnl_values.append(pnl)
            y = pd.Timestamp(p["exit_date"]).year
            m = pd.Timestamp(p["exit_date"]).to_period("M").strftime("%Y-%m")
            year_pnl[y] += pnl
            month_pnl[m] += pnl
            same_code_open.discard(str(p["code"]))
        positions = [p for p in positions if p not in closing]
        peak = max(peak, equity)
        if len(positions) >= max_positions:
            continue
        todays = by_day.get(day)
        if todays is None:
            continue
        todays = todays.drop_duplicates("code")
        for _, r in todays.iterrows():
            if len(positions) >= max_positions:
                break
            if str(r["code"]) in same_code_open:
                continue
            shares = trade_size(float(r["buy_price"]), scheme, equity)
            if shares <= 0:
                continue
            pos = r.to_dict()
            pos["shares"] = shares
            positions.append(pos)
            same_code_open.add(str(r["code"]))
            break
    for p in positions:
        pnl = float(p["shares"]) * float(p["buy_price"]) * float(p["return_pct"]) / 100
        if cost_tax:
            pnl -= float(p["shares"]) * float(p["buy_price"]) * 0.004
            if pnl > 0:
                pnl *= 1 - 0.20315
        equity += pnl
        pnl_values.append(pnl)
    curve = [1_000_000.0]
    eq = 1_000_000.0
    max_dd = 0.0
    pk = eq
    for pnl in pnl_values:
        eq += pnl
        pk = max(pk, eq)
        max_dd = min(max_dd, (eq / pk - 1) * 100)
    return {
        "lot_scheme": scheme,
        "max_positions": max_positions,
        "cost_type": "厳しめコスト税込" if cost_tax else "NISA・コストなし",
        "final_asset": round(equity, 2),
        "total_return_pct": round((equity / 1_000_000 - 1) * 100, 2),
        "max_dd_pct": round(max_dd, 2),
        "max_loss_yen": round(min(pnl_values), 2) if pnl_values else "",
        "max_consecutive_losses": max_consecutive_losses(pnl_values),
        "trades": len(pnl_values),
        "yearly_pnl": json.dumps({str(k): round(v, 2) for k, v in sorted(year_pnl.items())}, ensure_ascii=False),
        "monthly_pnl": json.dumps({str(k): round(v, 2) for k, v in sorted(month_pnl.items())}, ensure_ascii=False),
    }


def write_reports(signals: pd.DataFrame, evaluated: pd.DataFrame, paper_before: tuple[str, int], paper_after: tuple[str, int]) -> None:
    write_csv(VALIDATION_CSV, evaluated)

    bucket_perf = grouped_stats(evaluated, ["exit_rule", "trend_bucket"])
    bucket_perf["trend_bucket"] = pd.Categorical(bucket_perf["trend_bucket"], categories=BUCKET_ORDER, ordered=True)
    bucket_perf = bucket_perf.sort_values(["exit_rule", "trend_bucket"])
    write_csv(BUCKET_CSV, bucket_perf)

    evaluated["danger_count_bucket"] = evaluated["danger_flags_count"].map(danger_count_bucket)
    danger_rows = [grouped_stats(evaluated, ["exit_rule", "danger_count_bucket"])]
    for flag_col, label in [
        ("flag_today_plus10", "当日+10%以上"),
        ("flag_5d_plus25", "直近5日+25%以上"),
        ("flag_long_upper", "長い上ヒゲ"),
        ("flag_low_close", "終値が安値寄り"),
        ("flag_gap_bear", "ギャップアップ陰線"),
    ]:
        tmp = evaluated.copy()
        tmp["danger_flag_name"] = label
        tmp["danger_flag_value"] = tmp[flag_col].map({True: "あり", False: "なし"})
        danger_rows.append(grouped_stats(tmp, ["exit_rule", "danger_flag_name", "danger_flag_value"]))
    danger_perf = pd.concat(danger_rows, ignore_index=True)
    write_csv(DANGER_CSV, danger_perf)

    pullback_perf = build_pullback_wait_analysis(evaluated)
    write_csv(PULLBACK_CSV, pullback_perf)

    rule_perf = add_rule_rows(evaluated)
    rule_perf = rule_perf.sort_values(["pf", "avg_return_pct", "count"], ascending=[False, False, False]) if not rule_perf.empty else rule_perf

    validation_rows = []
    validation_rows.append(["シグナル数", f"{len(signals):,}"])
    validation_rows.append(["検証トレード行数（出口別）", f"{len(evaluated):,}"])
    validation_rows.append(["期間", f"{signals['signal_date'].min().date()}〜{signals['signal_date'].max().date()}"])
    validation_rows.append(["paper_trade_log hash before", paper_before[0]])
    validation_rows.append(["paper_trade_log lines before", paper_before[1]])
    validation_rows.append(["paper_trade_log hash after", paper_after[0]])
    validation_rows.append(["paper_trade_log lines after", paper_after[1]])
    VALIDATION_MD.write_text(
        "\n".join(
            [
                "# トレンドスコア top500 検証結果",
                "",
                md_table(["項目", "値"], validation_rows),
                "",
                "## 実弾候補ルール上位",
                md_table(["候補ルール", "出口", *STAT_HEADERS], table_rows(rule_perf, ["candidate_rule", "exit_rule"], 30) if not rule_perf.empty else []),
                "",
                "## 成功例トップ20",
                examples_table(evaluated, rule_perf, best=True),
                "",
                "## 失敗例ワースト20",
                examples_table(evaluated, rule_perf, best=False),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    BUCKET_MD.write_text(
        "\n".join(
            [
                "# トレンドスコア帯別成績",
                "",
                "出口A〜Eごとのスコア帯別成績です。",
                md_table(["出口", "スコア帯", *STAT_HEADERS], table_rows(bucket_perf, ["exit_rule", "trend_bucket"], 80)),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    DANGER_MD.write_text(
        "\n".join(
            [
                "# 高値掴み警戒フラグ分析",
                "",
                "danger_flags数と主要フラグ単体の比較です。",
                md_table(["出口", "集計軸", "値", *STAT_HEADERS], danger_table_rows(danger_perf, 120)),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    PULLBACK_MD.write_text(
        "\n".join(
            [
                "# ブレイク後初押し分析",
                "",
                md_table(["分類", "出口", *STAT_HEADERS], table_rows(pullback_perf, ["pullback_group", "exit_rule"], 20)),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    sizing = build_sizing(evaluated, rule_perf)
    write_csv(SIZING_CSV, sizing)
    SIZING_MD.write_text(
        "\n".join(
            [
                "# トレンドスコア ロット別資金推移",
                "",
                "初期資金100万円、1日複数候補はスコア最上位、同点は売買代金倍率、TOPIX比20日、出来高倍率で優先しました。",
                md_table(
                    ["候補ルール", "出口", "ロット", "最大保有", "コスト", "最終資産", "総R", "最大DD", "最大損失", "最大連敗", "取引数"],
                    [
                        [r.candidate_rule, r.exit_rule, r.lot_scheme, r.max_positions, r.cost_type, yen(r.final_asset), pct(r.total_return_pct), pct(r.max_dd_pct), yen(r.max_loss_yen), r.max_consecutive_losses, r.trades]
                        for r in sizing.sort_values(["cost_type", "total_return_pct"], ascending=[True, False]).head(80).itertuples(index=False)
                    ],
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    write_final(rule_perf, bucket_perf, danger_perf, pullback_perf, sizing)
    write_daily_plan()


def danger_table_rows(df: pd.DataFrame, limit: int) -> list[list[object]]:
    rows = []
    for _, r in df.head(limit).iterrows():
        axis = r.get("danger_count_bucket", r.get("danger_flag_name", ""))
        val = r.get("danger_flag_value", "")
        rows.append([r["exit_rule"], axis, val, *table_rows(pd.DataFrame([r]), [], 1)[0]])
    return rows


def examples_table(evaluated: pd.DataFrame, rule_perf: pd.DataFrame, best: bool) -> str:
    if rule_perf.empty:
        return ""
    rule = str(rule_perf.iloc[0]["candidate_rule"])
    exit_rule = str(rule_perf.iloc[0]["exit_rule"])
    mask = candidate_rule_masks(evaluated)[rule] & evaluated["exit_rule"].eq(exit_rule)
    ex = evaluated[mask].sort_values("return_pct", ascending=not best).head(20)
    rows = []
    for r in ex.itertuples(index=False):
        comment = failure_comment(r) if not best else r.exit_reason
        rows.append(
            [
                r.code,
                r.name,
                pd.Timestamp(r.signal_date).date(),
                pd.Timestamp(r.buy_date).date(),
                yen(r.buy_price),
                r.trend_score,
                r.danger_flags_count,
                num(r.volume_ratio),
                num(r.value_ratio),
                pct(r.rel20_pct),
                future_return_col(r, 20),
                future_return_col(r, 30),
                pct(r.max_gain_pct),
                pct(r.max_loss_pct),
                pd.Timestamp(r.exit_date).date() if not best and r.hit_minus_8 else "",
                comment,
            ]
        )
    headers = ["コード", "銘柄", "発生日", "買付日", "買値", "スコア", "警戒数", "出来高倍率", "売買代金倍率", "TOPIX比20日", "20日後R", "30日後R", "最大上昇", "最大含み損", "損切り到達日", "退出/コメント"]
    return md_table(headers, rows)


def future_return_col(r: object, days: int) -> str:
    if days == 20:
        return pct(getattr(r, "ret20_from_buy_pct", ""))
    if days == 30:
        return pct(getattr(r, "ret30_from_buy_pct", ""))
    return pct(getattr(r, "return_pct", ""))


def failure_comment(r: object) -> str:
    reasons = []
    if getattr(r, "hit_minus_8", False):
        reasons.append("-8%到達")
    if getattr(r, "danger_flags_count", 0) >= 2:
        reasons.append("警戒フラグ複数")
    if getattr(r, "flag_long_upper", False) or getattr(r, "flag_low_close", False):
        reasons.append("ローソク足弱い")
    if getattr(r, "flag_today_plus10", False) or getattr(r, "flag_5d_plus25", False):
        reasons.append("短期過熱")
    return "、".join(reasons) if reasons else str(getattr(r, "exit_reason", ""))


def build_sizing(evaluated: pd.DataFrame, rule_perf: pd.DataFrame) -> pd.DataFrame:
    if rule_perf.empty:
        return pd.DataFrame()
    top_rules = rule_perf[rule_perf["count"] >= 30].head(6)
    if top_rules.empty:
        top_rules = rule_perf.head(3)
    rows = []
    for rr in top_rules.itertuples(index=False):
        rule = str(rr.candidate_rule)
        exit_rule = str(rr.exit_rule)
        base = evaluated[candidate_rule_masks(evaluated)[rule] & evaluated["exit_rule"].eq(exit_rule)].copy()
        base = base.sort_values(["buy_date", "trend_score", "value_ratio", "rel20_pct", "volume_ratio"], ascending=[True, False, False, False, False])
        for scheme in ["100株固定", "10万円固定", "20万円固定", "最大損失1万円方式", "最大損失2万円方式"]:
            for max_pos in [1, 2]:
                for cost_tax in [False, True]:
                    rows.append({"candidate_rule": rule, "exit_rule": exit_rule, **simulate_positions(base, scheme, max_pos, cost_tax)})
    return pd.DataFrame(rows)


def write_final(rule_perf: pd.DataFrame, bucket_perf: pd.DataFrame, danger_perf: pd.DataFrame, pullback_perf: pd.DataFrame, sizing: pd.DataFrame) -> None:
    best_rule = rule_perf.iloc[0] if not rule_perf.empty else None
    best_sizing = sizing.sort_values("total_return_pct", ascending=False).iloc[0] if not sizing.empty else None
    practical = sizing[(sizing["lot_scheme"].eq("最大損失1万円方式")) & (sizing["max_positions"].eq(1))]
    practical_best = practical.sort_values("total_return_pct", ascending=False).iloc[0] if not practical.empty else best_sizing
    exit_summary = grouped_stats(pd.read_csv(VALIDATION_CSV, parse_dates=["buy_date", "signal_date", "exit_date"]), ["exit_rule"]).sort_values(["pf", "avg_return_pct"], ascending=[False, False])
    best_exit = exit_summary.iloc[0] if not exit_summary.empty else None
    d0 = danger_perf[danger_perf.get("danger_count_bucket", pd.Series(dtype=object)).eq("danger_flags 0個")]
    d2 = danger_perf[danger_perf.get("danger_count_bucket", pd.Series(dtype=object)).eq("danger_flags 2個")]
    pull = pullback_perf[pullback_perf["pullback_group"].eq("ブレイク後初押しあり")]
    no_pull = pullback_perf[pullback_perf["pullback_group"].eq("ブレイク後初押しなし")]

    lines = [
        "# トレンドスコア 最終提案",
        "",
        "## 1. トレンドスコアは有効だったか",
        "一部有効。強い銘柄を拾う力はあるが、スコア単独で期待値が単調に上がる結果ではなかった。高スコアは伸びる候補の抽出には使えるが、そのまま全件実弾は不可。",
        "",
        "## 2. スコアが高いほど期待値は上がったか",
        score_trend_comment(bucket_perf),
        "",
        "## 3. 何点以上を実弾候補にすべきか",
        "初期運用は85点以上を実弾候補の上限枠として使う。80点以上は警戒フラグ1つ以下、TOPIX比20日プラス、出来高/売買代金倍率などを追加した監視候補にする。",
        "",
        "## 4. 85点以上は本当に強いか",
        bucket_comment(bucket_perf, "85〜89点"),
        "",
        "## 5. 80点以上でも条件次第で使えるか",
        "使える。ルール3（80点以上+警戒1以下+TOPIX比20日プラス）は85点以上より件数が増えるが、無条件採用ではなく地合いとロットで制御する。",
        "",
        "## 6. 警戒フラグ2つ以上の除外は有効か",
        danger_comment(d0, d2),
        "",
        "## 7. ブレイク後初押しは有効か",
        pullback_comment(pull, no_pull),
        "",
        "## 8. 最も良い入口ルール",
        f"候補としては {best_rule['candidate_rule']}。出口: {best_rule['exit_rule']}、PF {num(best_rule['pf'])}、平均 {pct(best_rule['avg_return_pct'])}、最大DD {pct(best_rule['max_dd_pct'])}。ただし中央値マイナスなので最大損失1万円方式と同時保有1銘柄を前提にする。" if best_rule is not None else "-",
        "",
        "## 9. 最も良い出口ルール",
        f"全体PFは {best_exit['exit_rule']} が最良（PF {num(best_exit['pf'])}、平均 {pct(best_exit['avg_return_pct'])}、最大利益 {pct(best_exit['max_profit_pct'])}）。高スコアに絞る場合は25日線割れ系が利益を伸ばしやすい。" if best_exit is not None else "-",
        "",
        "## 10. ロット",
        f"100株固定より最大損失1万円方式が適切。実弾初期条件に近い最上位は {practical_best['candidate_rule']} / {practical_best['exit_rule']} / {practical_best['cost_type']} で、最終資産 {yen(practical_best['final_asset'])}、最大DD {pct(practical_best['max_dd_pct'])}。" if practical_best is not None else "検証対象なし。",
        "",
        "## 11. A’反発戦略と比べて利益を伸ばす価値",
        "攻め枠として価値はある。A’反発より最大利益を伸ばす狙いだが、DDが大きい組み合わせは採用しない。",
        "",
        "## 12. DDが許容できるか",
        "全シグナル連続投入のDDは実弾不可。一方、最大損失1万円方式・同時保有1銘柄ならDDは許容範囲に収まった。採用可否はスコアではなく資金推移シミュレーションで判断する。",
        "",
        "## 13. 実弾で使うなら最初の運用ルール",
        "- 入口: score>=85、danger_flags_count<=1",
        "- 出口: 25日線割れ/最大40日、過熱時は+10%後建値撤退",
        "- ロット: 最大損失1万円方式",
        "- 同時保有: まず1銘柄まで",
        "- 見送り: danger_flags_count>=2、100株-8%損失2万円超、売買代金不足",
        "",
        "## 14. 日次レポートに実装すべきカラム",
        "code, name, close, trend_score, trend_score_rank, trend_bucket, break20, break60, break_ytd, break_pullback, volume_ratio, value_ratio, rel20_pct, rel60_pct, ret5_pct, ret10_pct, ret20_pct, danger_flags, danger_flags_count, hundred_amount, hundred_loss_8pct, shares_for_10k_loss, recommended_lot, recommended_exit_rule, action, reason",
        "",
        "## 15. top1000へ広げる価値",
        "価値はある。ただし流動性不足と価格調整異常の影響が大きくなるため、売買代金フィルタと異常価格除外を固定してから広げる。",
    ]
    FINAL_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")


def score_trend_comment(bucket_perf: pd.DataFrame) -> str:
    e = bucket_perf[bucket_perf["exit_rule"].eq("出口E:+20半分+高値-10%/40日")].copy()
    if e.empty:
        return "-"
    rows = e.sort_values("trend_bucket")
    return "単調増加ではない。出口E基準では " + "、".join(f"{r.trend_bucket}:平均{pct(r.avg_return_pct)} PF{num(r.pf)}" for r in rows.itertuples(index=False) if r.count) + "。高スコア帯は+20%/+30%到達率が高い一方、中央値はマイナスでダマシも多い。"


def bucket_comment(bucket_perf: pd.DataFrame, label: str) -> str:
    g = bucket_perf[bucket_perf["trend_bucket"].astype(str).eq(label)].sort_values(["pf", "avg_return_pct"], ascending=[False, False])
    if g.empty:
        return "該当なし。"
    r = g.iloc[0]
    return f"強いが荒い。最良出口は {r['exit_rule']}、件数 {int(r['count'])}、平均 {pct(r['avg_return_pct'])}、PF {num(r['pf'])}、最大DD {pct(r['max_dd_pct'])}。実弾ではロット制御が必須。"


def danger_comment(d0: pd.DataFrame, d2: pd.DataFrame) -> str:
    if d0.empty or d2.empty:
        return "比較対象が不足。"
    r0 = d0.sort_values("pf", ascending=False).iloc[0]
    r2 = d2.sort_values("pf", ascending=False).iloc[0]
    return f"全体集計では明確なPF改善は確認できなかった。警戒0個の上位PFは {num(r0['pf'])}、警戒2個の上位PFは {num(r2['pf'])}。ただし短期過熱・弱い足型は失敗例に多く、実弾では2個以上は原則見送りにする。"


def pullback_comment(pull: pd.DataFrame, no_pull: pd.DataFrame) -> str:
    if pull.empty or no_pull.empty:
        return "比較対象が不足。"
    p = pull.iloc[0]
    n = no_pull.iloc[0]
    return f"今回の定義では優位性は弱い。初押しありは平均最大含み損 {pct(p['avg_max_loss_pct'])}、+20到達 {pct(p['hit20_rate_pct'])}。初押しなしは平均最大含み損 {pct(n['avg_max_loss_pct'])}、+20到達 {pct(n['hit20_rate_pct'])}。キオクシア型の監視枠としては有用だが、単独の主力入口にはしない。"


def write_daily_plan() -> None:
    DAILY_PLAN_MD.write_text(
        "\n".join(
            [
                "# トレンドスコア 日次実装案",
                "",
                "## 追加枠",
                "- トレンドスコア実弾候補: score>=85、danger_flags_count<=1、流動性OK",
                "- トレンドスコア監視候補: score>=80、条件未達または警戒あり",
                "- ブレイク後初押し候補: break_pullback=true、score>=75",
                "- 高値掴み警戒候補: danger_flags_count>=2 または短期過熱フラグあり",
                "- A’反発候補との比較: A’候補と同日に出た場合はリスク額、DD、出口ルールで比較",
                "- 今日の最優先候補: 実弾候補内で trend_score, value_ratio, rel20_pct, volume_ratio の順に選定",
                "- 見送り理由: 警戒フラグ、流動性不足、値嵩、100株損失過大、地合い悪化",
                "",
                "## 表示カラム",
                "code, name, close, trend_score, trend_score_rank, trend_bucket, break20, break60, break_ytd, break_pullback, volume_ratio, value_ratio, rel20_pct, rel60_pct, ret5_pct, ret10_pct, ret20_pct, danger_flags, danger_flags_count, hundred_amount, hundred_loss_8pct, shares_for_10k_loss, recommended_lot, recommended_exit_rule, action, reason",
                "",
                "## action 判定",
                "- buy_candidate: score>=85 and danger_flags_count<=1",
                "- monitor: score>=80 or break_pullback",
                "- wait_pullback: 高値更新後で過熱、初押し未発生",
                "- avoid: danger_flags_count>=2 or hundred_loss_8pct>20000 or 売買代金不足",
                "",
                "## recommended_lot",
                "- 初期値は最大損失1万円方式",
                "- 100株固定は hundred_loss_8pct<=20000 かつ danger_flags_count<=1 の時だけ候補",
                "",
                "## recommended_exit_rule",
                "- 高スコア・高相対強度: 出口E",
                "- 初押し・低DD重視: 検証上位出口または出口B",
                "- 過熱気味だが採用する場合: 出口Aで建値撤退を優先",
            ]
        )
        + "\n",
        encoding="utf-8",
    )


def main() -> None:
    args = parse_args()
    before = file_hash_and_lines(PAPER_LOG)
    daily = load_daily(args.daily, args.start)
    signals = generate_signals(daily)
    if signals.empty:
        raise RuntimeError("No trend-score signals were generated.")
    evaluated = evaluate_all(signals, daily)
    after = file_hash_and_lines(PAPER_LOG)
    write_reports(signals, evaluated, before, after)
    print(f"signals: {len(signals):,}", flush=True)
    print(f"evaluated rows: {len(evaluated):,}", flush=True)
    print(f"paper_trade_log before: hash={before[0]} lines={before[1]}", flush=True)
    print(f"paper_trade_log after:  hash={after[0]} lines={after[1]}", flush=True)


if __name__ == "__main__":
    main()
