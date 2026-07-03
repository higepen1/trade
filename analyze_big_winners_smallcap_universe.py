#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path

import pandas as pd

from validate_trend_score_top500 import DEFAULT_DAILY, danger_flags, load_daily, md_table
from search_a_prime_filters_longterm import max_consecutive_losses


TOP500_DAILY = Path("data/jp_stocks_daily_yfinance_top500_longterm.csv")
EXTRA_DAILY = Path("data/jp_stocks_daily_yfinance.csv")
TOP500_UNIVERSE = Path("data/jp_stocks_top500_longterm.csv")
PAPER_LOG = Path("data/paper_trade_log.csv")
OUT_DIR = Path("output")

CHECK_MD = OUT_DIR / "smallcap_universe_check.md"
SUMMARY_MD = OUT_DIR / "big_winners_smallcap_summary.md"
CASES_CSV = OUT_DIR / "big_winners_smallcap_cases.csv"
PATTERNS_MD = OUT_DIR / "big_winners_smallcap_patterns.md"
FAILURES_MD = OUT_DIR / "big_winners_smallcap_failure_patterns.md"
BACKTEST_MD = OUT_DIR / "big_winners_smallcap_backtest.md"
DAILY_RULE_MD = OUT_DIR / "smallcap_daily_screening_rule_proposal.md"


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="小型込みの大上昇パターンを分析します。")
    p.add_argument("--top500-daily", type=Path, default=TOP500_DAILY)
    p.add_argument("--extra-daily", type=Path, default=EXTRA_DAILY)
    p.add_argument("--top500-universe", type=Path, default=TOP500_UNIVERSE)
    p.add_argument("--start", default="2021-04-07")
    return p.parse_args()


def sha_lines(path: Path) -> tuple[str, int]:
    h = hashlib.sha256()
    lines = 0
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
            lines += chunk.count(b"\n")
    return h.hexdigest(), lines


def fnum(v: object, d: int = 2) -> str:
    if v is None or v == "" or pd.isna(v):
        return "-"
    return f"{float(v):,.{d}f}".rstrip("0").rstrip(".")


def fpct(v: object) -> str:
    if v is None or v == "" or pd.isna(v):
        return "-"
    return f"{float(v):.2f}%"


def daily_union(args: argparse.Namespace) -> tuple[dict[str, pd.DataFrame], set[str], set[str]]:
    top500_codes = set(pd.read_csv(args.top500_universe, dtype={"code": str})["code"])
    top_raw = pd.read_csv(args.top500_daily, dtype={"code": str}, parse_dates=["date"], low_memory=False)
    extra_codes: set[str] = set()
    frames = [top_raw]
    if args.extra_daily.exists():
        extra_raw = pd.read_csv(args.extra_daily, dtype={"code": str}, parse_dates=["date"], low_memory=False)
        extra_raw = extra_raw[(extra_raw["date"] >= pd.Timestamp(args.start)) & (~extra_raw["code"].isin(top500_codes))].copy()
        extra_codes = set(extra_raw["code"].unique())
        if not extra_raw.empty:
            frames.append(extra_raw)
    combined = pd.concat(frames, ignore_index=True).drop_duplicates(["date", "code"], keep="last")
    tmp = OUT_DIR / "_tmp_smallcap_combined_daily.csv"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    combined.to_csv(tmp, index=False)
    try:
        daily = load_daily(tmp, args.start)
    finally:
        tmp.unlink(missing_ok=True)
    return daily, top500_codes, extra_codes


def add_future_features(daily: dict[str, pd.DataFrame]) -> None:
    for code, g in list(daily.items()):
        x = g.copy()
        close = x["close"].astype(float)
        high = x["high"].astype(float)
        low = x["low"].astype(float)
        value = x["value"].astype(float)
        x["ret1_pct"] = close.pct_change() * 100
        x["body_pct"] = (x["close"] - x["open"]) / x["open"] * 100
        x["dist_ma25_pct"] = (close / x["ma25"] - 1) * 100
        x["value_avg20_ratio_20d"] = x["value_avg20"] / x["value_avg20"].shift(20)
        x["high20_current"] = high.rolling(20).max()
        x["near_high20_pct"] = (close / x["high20_current"] - 1) * 100
        x["value_high_5d"] = (value > x["value_avg20"] * 1.5).rolling(5).sum()
        x["quiet_value_days_20"] = (value.shift(1) < x["value_avg20"].shift(1) * 0.8).rolling(20).sum()
        x["recent_high10"] = high.shift(1).rolling(10).max()
        x["pullback_from_recent_high_pct"] = (close / x["recent_high10"] - 1) * 100
        x["stop_high_like"] = x["ret1_pct"] >= 18
        x["stop_high_streak"] = x["stop_high_like"].rolling(3).sum()
        x["next_gap_pct"] = (x["open"].shift(-1) / close - 1) * 100
        x["next_ret_open_to_close_pct"] = (x["close"].shift(-1) / x["open"].shift(-1) - 1) * 100
        for days in [20, 40, 60]:
            fut_high = pd.concat([high.shift(-i) for i in range(1, days + 1)], axis=1).max(axis=1)
            fut_low = pd.concat([low.shift(-i) for i in range(1, days + 1)], axis=1).min(axis=1)
            x[f"max_gain_{days}d_pct"] = (fut_high / close - 1) * 100
            x[f"max_loss_{days}d_pct"] = (fut_low / close - 1) * 100
        bad_cols = [x["bad_price_adjustment"].astype(bool).shift(-i, fill_value=False) for i in range(0, 61)]
        x["bad_price_window_60"] = pd.concat(bad_cols, axis=1).max(axis=1).astype(bool)
        x["abnormal_future_return_60"] = x["max_gain_60d_pct"] > 1000
        daily[code] = x


def universe_label(code: str, top500_codes: set[str], extra_codes: set[str]) -> str:
    if code in top500_codes:
        return "universe_A_top500"
    if code in extra_codes:
        return "universe_D_available_extra"
    return "unknown"


def big_winner_cases(daily: dict[str, pd.DataFrame], top500_codes: set[str], extra_codes: set[str]) -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    for code, g in daily.items():
        last_i = -1000
        for i, row in g.iterrows():
            if i < 80 or i + 60 >= len(g) or bool(row.get("bad_price_window_60", False)) or bool(row.get("abnormal_future_return_60", False)):
                continue
            hit20 = row["max_gain_20d_pct"] >= 20
            hit30 = row["max_gain_40d_pct"] >= 30
            hit50 = row["max_gain_60d_pct"] >= 50
            hit100 = row["max_gain_60d_pct"] >= 100
            if not (hit20 or hit30 or hit50 or hit100):
                continue
            if i - last_i < 20:
                continue
            flags = danger_flags(row)
            rows.append(
                {
                    "code": code,
                    "name": row["name"],
                    "signal_date": row["date"].date().isoformat(),
                    "universe": universe_label(code, top500_codes, extra_codes),
                    "close": round(float(row["close"]), 4),
                    "max_gain_20d_pct": round(float(row["max_gain_20d_pct"]), 4),
                    "max_gain_40d_pct": round(float(row["max_gain_40d_pct"]), 4),
                    "max_gain_60d_pct": round(float(row["max_gain_60d_pct"]), 4),
                    "hit_20d_20": bool(hit20),
                    "hit_40d_30": bool(hit30),
                    "hit_60d_50": bool(hit50),
                    "hit_60d_100": bool(hit100),
                    "value_ratio": round(float(row["value_ratio"]), 4) if pd.notna(row["value_ratio"]) else "",
                    "volume_ratio": round(float(row["volume_ratio"]), 4) if pd.notna(row["volume_ratio"]) else "",
                    "value_avg20": round(float(row["value_avg20"]), 2) if pd.notna(row["value_avg20"]) else "",
                    "quiet_value_days_20": int(row["quiet_value_days_20"]) if pd.notna(row["quiet_value_days_20"]) else "",
                    "break20": bool(row["break20"]),
                    "break60": bool(row["break60"]),
                    "break_ytd": bool(row["break_ytd"]),
                    "ret1_pct": round(float(row["ret1_pct"]), 4) if pd.notna(row["ret1_pct"]) else "",
                    "next_gap_pct": round(float(row["next_gap_pct"]), 4) if pd.notna(row["next_gap_pct"]) else "",
                    "pullback_from_recent_high_pct": round(float(row["pullback_from_recent_high_pct"]), 4) if pd.notna(row["pullback_from_recent_high_pct"]) else "",
                    "dist_ma25_pct": round(float(row["dist_ma25_pct"]), 4) if pd.notna(row["dist_ma25_pct"]) else "",
                    "rel20_pct": round(float(row["rel20_pct"]), 4) if pd.notna(row["rel20_pct"]) else "",
                    "rel60_pct": round(float(row["rel60_pct"]), 4) if pd.notna(row["rel60_pct"]) else "",
                    "stop_high_like": bool(row["stop_high_like"]),
                    "stop_high_streak": int(row["stop_high_streak"]) if pd.notna(row["stop_high_streak"]) else 0,
                    "danger_flags": ";".join(flags),
                    "danger_flags_count": len(flags),
                    "liquid_50m": bool(row["value_avg20"] >= 50_000_000) if pd.notna(row["value_avg20"]) else False,
                    "liquid_100m": bool(row["value_avg20"] >= 100_000_000) if pd.notna(row["value_avg20"]) else False,
                    "tradable": bool((row["value_avg20"] >= 50_000_000) and (row["close"] >= 300) and len(flags) < 3),
                }
            )
            last_i = int(i)
    return pd.DataFrame(rows)


def pattern_masks(g: pd.DataFrame) -> dict[str, pd.Series]:
    pattern_a = (
        g["break20"]
        & (g["value_ratio"] >= 2)
        & (g["volume_ratio"] >= 2)
        & (g["rel20_pct"] > 0)
        & (g["ret1_pct"] < 15)
        & ~g["danger_long_upper"]
        & (g["close_position"] >= 0.70)
    )
    init_big = ((g["ret1_pct"] >= 10) | ((g["body_pct"] >= 7) & (g["value_ratio"] >= 2))).shift(3).rolling(8).max().fillna(False).astype(bool)
    pattern_b = init_big & g["pullback_from_recent_high_pct"].between(-15, -5) & (g["close"] >= g["ma25"]) & g["volume_contract"] & g["bullish"]
    pattern_c = (g["value_avg20_ratio_20d"] >= 2) & (g["value_high_5d"] >= 5) & (g["near_high20_pct"] >= -12) & (g["close"] >= g["ma25"]) & g["break20"]
    pattern_d = (g["ret1_pct"] >= 20) | g["stop_high_like"] | (g["ret5_pct"] >= 50) | g["danger_long_upper"] | g["danger_low_value"] | (g["next_gap_pct"] >= 10)
    return {
        "A_小型初動ブレイク": pattern_a.fillna(False),
        "B_材料急騰後の初押し": pattern_b.fillna(False),
        "C_出来高急増からの継続": pattern_c.fillna(False),
        "D_危険な小型急騰": pattern_d.fillna(False),
    }


def evaluate_pattern_signals(daily: dict[str, pd.DataFrame], top500_codes: set[str], extra_codes: set[str]) -> pd.DataFrame:
    rows = []
    for code, g in daily.items():
        masks = pattern_masks(g)
        for pattern, mask in masks.items():
            last_i = -1000
            for i in g.index[mask]:
                if i < 80 or i + 61 >= len(g) or int(i) - last_i < 10 or bool(g.loc[i : i + 60, "bad_price_adjustment"].any()):
                    continue
                row = g.loc[i]
                flags = danger_flags(row)
                score = pattern_signal_score(row, pattern)
                rows.append(
                    {
                        "code": code,
                        "name": row["name"],
                        "signal_date": row["date"],
                        "buy_date": g.loc[i + 1, "date"],
                        "buy_price": float(g.loc[i + 1, "open"]),
                        "pattern": pattern,
                        "condition_score": score,
                        "universe": universe_label(code, top500_codes, extra_codes),
                        "value_avg20": float(row["value_avg20"]) if pd.notna(row["value_avg20"]) else 0,
                        "value_ratio": float(row["value_ratio"]) if pd.notna(row["value_ratio"]) else 0,
                        "volume_ratio": float(row["volume_ratio"]) if pd.notna(row["volume_ratio"]) else 0,
                        "ret1_pct": float(row["ret1_pct"]) if pd.notna(row["ret1_pct"]) else 0,
                        "ret5_pct": float(row["ret5_pct"]) if pd.notna(row["ret5_pct"]) else 0,
                        "rel20_pct": float(row["rel20_pct"]) if pd.notna(row["rel20_pct"]) else 0,
                        "danger_flags": ";".join(flags),
                        "danger_flags_count": len(flags),
                        "tradable": bool((row["value_avg20"] >= 50_000_000) and (row["close"] >= 300) and len(flags) < 3),
                    }
                )
                last_i = int(i)
    out = pd.DataFrame(rows)
    if not out.empty:
        out = out.sort_values(["buy_date", "condition_score", "value_ratio", "rel20_pct"], ascending=[True, False, False, False]).reset_index(drop=True)
    return out


def pattern_signal_score(row: pd.Series, pattern: str) -> int:
    score = 0
    score += min(20, int(max(0, row.get("value_ratio", 0)) * 3))
    score += min(20, int(max(0, row.get("volume_ratio", 0)) * 3))
    score += 10 if bool(row.get("break20", False)) else 0
    score += 10 if bool(row.get("break60", False)) else 0
    score += min(20, int(max(0, row.get("rel20_pct", 0)) / 2))
    score += 10 if row.get("value_avg20", 0) >= 100_000_000 else 0
    if pattern.startswith("D_"):
        score += 30
    return int(score)


EXIT_RULES = [
    ("出口A:+20/-8/40日", "tp20_stop8_40"),
    ("出口B:25日線割れ/40日", "ma25_40"),
    ("出口C:+30/-10/60日", "tp30_stop10_60"),
    ("出口D:+10後建値/30日", "be10_30"),
]


def evaluate_exit(g: pd.DataFrame, buy_date: pd.Timestamp, buy_price: float, mode: str) -> dict[str, object] | None:
    idx = g.index[g["date"].dt.normalize().eq(pd.Timestamp(buy_date).normalize())]
    if not len(idx):
        return None
    start = int(idx[0])
    max_days = 60 if mode == "tp30_stop10_60" else 40 if mode in {"tp20_stop8_40", "ma25_40"} else 30
    future = g.iloc[start : start + max_days].copy()
    if len(future) < 5 or bool(future["bad_price_adjustment"].any()):
        return None
    stop = buy_price * (0.90 if mode == "tp30_stop10_60" else 0.92)
    dyn_stop = stop
    peak = buy_price
    for day, row in enumerate(future.itertuples(index=False), start=1):
        high = float(row.high)
        low = float(row.low)
        close = float(row.close)
        peak = max(peak, high)
        if mode == "be10_30" and peak >= buy_price * 1.10:
            dyn_stop = max(dyn_stop, buy_price)
        if low <= dyn_stop:
            return exit_result(future.iloc[:day], buy_price, dyn_stop, day, "stop")
        if mode == "tp20_stop8_40" and high >= buy_price * 1.20:
            return exit_result(future.iloc[:day], buy_price, buy_price * 1.20, day, "take_profit")
        if mode == "tp30_stop10_60" and high >= buy_price * 1.30:
            return exit_result(future.iloc[:day], buy_price, buy_price * 1.30, day, "take_profit")
        if mode == "ma25_40" and pd.notna(row.ma25) and close < float(row.ma25):
            return exit_result(future.iloc[:day], buy_price, close, day, "ma25_break")
    return exit_result(future, buy_price, float(future.iloc[-1]["close"]), len(future), "timeout")


def exit_result(future: pd.DataFrame, buy: float, exit_price: float, days: int, reason: str) -> dict[str, object]:
    return {
        "return_pct": round((exit_price / buy - 1) * 100, 4),
        "holding_days": days,
        "exit_reason": reason,
        "max_gain_pct": round((float(future["high"].max()) / buy - 1) * 100, 4),
        "max_loss_pct": round((float(future["low"].min()) / buy - 1) * 100, 4),
    }


def trade_stats(returns: list[float]) -> dict[str, object]:
    if not returns:
        return {"trades": 0, "avg_return_pct": "", "win_rate_pct": "", "pf": "", "max_dd_pct": "", "max_consecutive_losses": ""}
    wins = [r for r in returns if r > 0]
    losses = [r for r in returns if r < 0]
    eq = peak = 0.0
    max_dd = 0.0
    for r in returns:
        eq += r
        peak = max(peak, eq)
        max_dd = min(max_dd, eq - peak)
    return {
        "trades": len(returns),
        "avg_return_pct": round(float(pd.Series(returns).mean()), 2),
        "win_rate_pct": round(float((pd.Series(returns) > 0).mean() * 100), 2),
        "pf": round(sum(wins) / -sum(losses), 2) if losses else "",
        "max_dd_pct": round(max_dd, 2),
        "max_consecutive_losses": max_consecutive_losses(returns),
    }


def backtest(signals: pd.DataFrame, daily: dict[str, pd.DataFrame]) -> tuple[pd.DataFrame, pd.DataFrame]:
    trade_rows = []
    if signals.empty:
        return pd.DataFrame(), pd.DataFrame()
    for exit_name, mode in EXIT_RULES:
        for _, sig in signals.iterrows():
            if str(sig["pattern"]).startswith("D_"):
                continue
            res = evaluate_exit(daily[str(sig["code"])], pd.Timestamp(sig["buy_date"]), float(sig["buy_price"]), mode)
            if res is None:
                continue
            trade_rows.append({**sig.to_dict(), "exit_rule": exit_name, **res})
    trades = pd.DataFrame(trade_rows)
    if trades.empty:
        return trades, pd.DataFrame()
    sim_rows = []
    for loss_budget in [5_000, 10_000]:
        for (pattern, exit_rule), g in trades.groupby(["pattern", "exit_rule"]):
            selected = select_one_position(g, loss_budget)
            sim_rows.append({"loss_budget_yen": loss_budget, "pattern": pattern, "exit_rule": exit_rule, **trade_stats(selected["return_pct"].astype(float).tolist()), "selected_trades": len(selected)})
    return trades, pd.DataFrame(sim_rows)


def select_one_position(g: pd.DataFrame, loss_budget: int) -> pd.DataFrame:
    rows = []
    current_exit = pd.Timestamp.min
    for _, day_g in g.sort_values(["buy_date", "condition_score", "value_ratio", "rel20_pct"], ascending=[True, False, False, False]).groupby("buy_date", sort=True):
        cand = day_g.iloc[0]
        buy_date = pd.Timestamp(cand["buy_date"])
        if buy_date <= current_exit:
            continue
        shares = int(loss_budget // (float(cand["buy_price"]) * 0.08))
        if shares <= 0:
            continue
        current_exit = buy_date + pd.tseries.offsets.BDay(int(cand["holding_days"]))
        rows.append(cand)
    return pd.DataFrame(rows)


def summarize_cases(cases: pd.DataFrame) -> pd.DataFrame:
    if cases.empty:
        return pd.DataFrame()
    rows = []
    for universe, g in cases.groupby("universe"):
        rows.append(
            {
                "universe": universe,
                "cases": len(g),
                "codes": g["code"].nunique(),
                "hit20_20": int(g["hit_20d_20"].sum()),
                "hit40_30": int(g["hit_40d_30"].sum()),
                "hit60_50": int(g["hit_60d_50"].sum()),
                "hit60_100": int(g["hit_60d_100"].sum()),
                "tradable_cases": int(g["tradable"].sum()),
                "low_liquidity_excluded": int((~g["liquid_50m"]).sum()),
                "liquid_100m_cases": int(g["liquid_100m"].sum()),
            }
        )
    for label in ["universe_B_top1000", "universe_C_top2000"]:
        rows.append({"universe": label, "cases": "データ未整備", "codes": "データ未整備", "hit20_20": "", "hit40_30": "", "hit60_50": "", "hit60_100": "", "tradable_cases": "", "low_liquidity_excluded": "", "liquid_100m_cases": ""})
    return pd.DataFrame(rows)


def rows_table(headers: list[str], rows: list[list[object]]) -> str:
    return md_table(headers, rows)


def write_reports(args: argparse.Namespace, daily: dict[str, pd.DataFrame], top500_codes: set[str], extra_codes: set[str], cases: pd.DataFrame, signals: pd.DataFrame, trades: pd.DataFrame, sim: pd.DataFrame, before: tuple[str, int], after: tuple[str, int]) -> None:
    top500 = pd.read_csv(args.top500_universe, dtype={"code": str})
    has3984_top = top500["code"].eq("3984").any()
    has3984_daily = any(code == "3984" for code in daily)
    has3984_screen = False
    all_codes = sorted(daily)
    extra_avail = sorted(extra_codes)
    CHECK_MD.write_text(
        "\n".join(
            [
                "# 小型込みユニバース確認",
                "",
                rows_table(
                    ["確認項目", "結果"],
                    [
                        ["3984がtop500に含まれるか", "含まれない" if not has3984_top else "含まれる"],
                        ["3984の日足データが存在するか", "存在しない" if not has3984_daily else "存在する"],
                        ["3984が日次スクリーニング対象か", "対象外" if not has3984_screen else "対象"],
                        ["top500選定基準", "取得済み日足の直近60本平均売買代金順。時価総額順ではない。"],
                        ["top500日足銘柄数", len(top500_codes)],
                        ["追加日足銘柄数", len(extra_codes)],
                        ["分析可能な総銘柄数", len(all_codes)],
                        ["top1000/top2000", "既存日足データなし。追加取得が必要。"],
                        ["paper_trade_log before", f"lines={before[1]}, sha256={before[0]}"],
                        ["paper_trade_log after", f"lines={after[1]}, sha256={after[0]}"],
                    ],
                ),
                "",
                "## 利用できた追加銘柄",
                ", ".join(extra_avail) if extra_avail else "なし",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    cases.to_csv(CASES_CSV, index=False, encoding="utf-8-sig")
    summary = summarize_cases(cases)
    SUMMARY_MD.write_text(summary_markdown(summary, cases), encoding="utf-8")
    PATTERNS_MD.write_text(pattern_markdown(signals, trades), encoding="utf-8")
    FAILURES_MD.write_text(failure_markdown(cases, signals, trades), encoding="utf-8")
    BACKTEST_MD.write_text(backtest_markdown(sim, trades), encoding="utf-8")
    DAILY_RULE_MD.write_text(rule_markdown(), encoding="utf-8")


def summary_markdown(summary: pd.DataFrame, cases: pd.DataFrame) -> str:
    rows = summary.fillna("").values.tolist() if not summary.empty else []
    top = cases.sort_values("max_gain_60d_pct", ascending=False).head(30) if not cases.empty else pd.DataFrame()
    top_rows = [
        [r.code, r.name, r.signal_date, r.universe, fpct(r.max_gain_20d_pct), fpct(r.max_gain_40d_pct), fpct(r.max_gain_60d_pct), fnum(r.value_ratio), fnum(r.volume_ratio), fpct(r.rel20_pct), r.danger_flags or "-"]
        for r in top.itertuples(index=False)
    ]
    return "\n".join(
        [
            "# 小型込み 大上昇銘柄サマリー",
            "",
            "## ユニバース別",
            md_table(["universe", "cases", "codes", "20日+20", "40日+30", "60日+50", "60日+100", "現実売買可", "流動性不足除外", "1億円流動性"], rows),
            "",
            "## 大上昇ケース上位",
            md_table(["code", "name", "date", "universe", "20d max", "40d max", "60d max", "value倍率", "vol倍率", "rel20", "danger"], top_rows),
            "",
            "## 結論",
            "- 現在の手元データではtop500外の長期小型データが不足しており、top500での取り逃がし量は厳密には測れない。",
            "- top1000/top2000比較には、JPX全銘柄から売買代金順位を再作成し、5年日足を追加取得する必要がある。",
            "- 小型枠を追加する価値はあるが、売買代金5,000万円/1億円、株価300円以上、異常価格除外を固定してから実弾判定すべき。",
        ]
    ) + "\n"


def pattern_markdown(signals: pd.DataFrame, trades: pd.DataFrame) -> str:
    rows = []
    if not signals.empty:
        for pattern, g in signals.groupby("pattern"):
            rows.append([pattern, len(g), g["code"].nunique(), int(g["tradable"].sum()), fnum(g["value_ratio"].median()), fnum(g["volume_ratio"].median()), fpct(g["rel20_pct"].median()), fnum(g["danger_flags_count"].median())])
    examples = signals.sort_values(["condition_score", "value_ratio"], ascending=[False, False]).head(30) if not signals.empty else pd.DataFrame()
    ex_rows = [[r.pattern, r.code, r.name, pd.Timestamp(r.signal_date).date(), fnum(r.condition_score), fnum(r.value_ratio), fnum(r.volume_ratio), fpct(r.rel20_pct), r.danger_flags or "-"] for r in examples.itertuples(index=False)]
    return "\n".join(
        [
            "# 小型込み 上昇パターン分析",
            "",
            md_table(["pattern", "signals", "codes", "tradable", "value倍率中央値", "volume倍率中央値", "rel20中央値", "danger中央値"], rows),
            "",
            "## シグナル例",
            md_table(["pattern", "code", "name", "date", "score", "value倍率", "volume倍率", "rel20", "danger"], ex_rows),
            "",
            "## 所見",
            "- パターンAは初動ブレイク候補。上ヒゲなし・高値引け・当日+15%未満を要求し、高値掴みを抑える。",
            "- パターンBは材料急騰後の初押し候補。出来高減少と25日線維持を重視する。",
            "- パターンCは出来高急増後の継続候補。売買代金の水準維持を重視する。",
            "- パターンDは買いではなく除外・警戒パターン。",
        ]
    ) + "\n"


def failure_markdown(cases: pd.DataFrame, signals: pd.DataFrame, trades: pd.DataFrame) -> str:
    fail_rows = []
    if not signals.empty:
        checks = {
            "出来高急増後に即失速": (signals["volume_ratio"] >= 2) & (signals.get("ret1_pct", 0) > 0) & (signals["danger_flags"].str.contains("終値が安値寄り", na=False)),
            "長い上ヒゲ": signals["danger_flags"].str.contains("長い上ヒゲ", na=False),
            "終値が安値寄り": signals["danger_flags"].str.contains("終値が安値寄り", na=False),
            "ギャップアップ陰線": signals["danger_flags"].str.contains("ギャップアップ陰線", na=False),
            "当日+15%以上": signals["ret1_pct"] >= 15,
            "直近5日+40%以上": signals["ret5_pct"] >= 40,
            "売買代金不足": signals["value_avg20"] < 50_000_000,
        }
        for label, mask in checks.items():
            g = signals[mask]
            fail_rows.append([label, len(g), g["code"].nunique(), int(g["tradable"].sum())])
    stop_rows = []
    if not cases.empty:
        stop = cases[cases["stop_high_like"]]
        stop_rows = [[r.code, r.name, r.signal_date, fpct(r.ret1_pct), fpct(r.next_gap_pct), fpct(r.max_gain_20d_pct), r.danger_flags or "-"] for r in stop.sort_values("max_gain_20d_pct", ascending=False).head(30).itertuples(index=False)]
    return "\n".join(
        [
            "# 小型込み 失敗パターン分析",
            "",
            md_table(["failure_pattern", "signals", "codes", "tradable"], fail_rows),
            "",
            "## ストップ高風シグナル後の例",
            md_table(["code", "name", "date", "当日R", "翌日GU", "20日最大", "danger"], stop_rows),
            "",
            "## 除外方針",
            "- 当日+15%以上、直近5日+40%以上、長い上ヒゲ、終値安値寄り、ギャップアップ陰線は警戒。",
            "- 売買代金20日平均5,000万円未満は、成績が良くても実弾候補にしない。",
            "- ストップ高後に翌日大幅GUするケースは、signal翌営業日始値で期待値が消える可能性を別管理する。",
        ]
    ) + "\n"


def backtest_markdown(sim: pd.DataFrame, trades: pd.DataFrame) -> str:
    rows = []
    if not sim.empty:
        for r in sim.sort_values(["loss_budget_yen", "pf", "avg_return_pct"], ascending=[True, False, False]).itertuples(index=False):
            rows.append([f"{r.loss_budget_yen:,.0f}円", r.pattern, r.exit_rule, r.selected_trades, fpct(r.avg_return_pct), fpct(r.win_rate_pct), fnum(r.pf), fpct(r.max_dd_pct), r.max_consecutive_losses])
    return "\n".join(
        [
            "# 小型込み パターン別バックテスト",
            "",
            "signal_date翌営業日始値、同時保有1銘柄、1日複数候補は条件スコア最上位のみ。",
            md_table(["損失枠", "pattern", "exit", "trades", "avg", "win", "PF", "maxDD", "max連敗"], rows),
            "",
            "## 注意",
            "- 手元の小型長期データが不足しているため、結果はtop500中心。",
            "- 小型を実運用に使うには、top1000/top2000/全上場の5年日足取得後に再検証が必要。",
        ]
    ) + "\n"


def rule_markdown() -> str:
    return "\n".join(
        [
            "# 小型枠 日次スクリーニング案",
            "",
            "## 追加する枠",
            "- 小型初動ブレイク",
            "- 材料急騰後の初押し",
            "- 出来高急増からの継続",
            "- 危険な小型急騰",
            "",
            "## 最低条件",
            "- 売買代金20日平均 5,000万円以上",
            "- 実弾候補は売買代金20日平均 1億円以上を優先",
            "- 株価300円以上",
            "- 上場直後で75本未満は別枠",
            "- 異常価格・株式分割ミスを除外",
            "",
            "## 小型専用スコア案",
            "- 20日/60日高値更新",
            "- 売買代金倍率、出来高倍率",
            "- TOPIX比20日/60日",
            "- 初動当日リターンが+15%未満",
            "- 上ヒゲなし、高値引け",
            "- 直近5日+40%以上は減点",
            "- 売買代金不足は実弾不可",
            "",
            "## 実運用",
            "- 最大損失5,000円〜1万円方式",
            "- score上位でもdangerが多いものは押し目待ち",
            "- A’反発候補とは別枠で表示する",
        ]
    ) + "\n"


def main() -> None:
    args = parse_args()
    before = sha_lines(PAPER_LOG)
    daily, top500_codes, extra_codes = daily_union(args)
    add_future_features(daily)
    cases = big_winner_cases(daily, top500_codes, extra_codes)
    signals = evaluate_pattern_signals(daily, top500_codes, extra_codes)
    trades, sim = backtest(signals, daily)
    after = sha_lines(PAPER_LOG)
    write_reports(args, daily, top500_codes, extra_codes, cases, signals, trades, sim, before, after)
    print(f"codes={len(daily)} top500={len(top500_codes)} extra={len(extra_codes)}")
    print(f"cases={len(cases)} signals={len(signals)} trades={len(trades)}")
    print(f"paper before lines={before[1]} sha={before[0]}")
    print(f"paper after  lines={after[1]} sha={after[0]}")


if __name__ == "__main__":
    main()
