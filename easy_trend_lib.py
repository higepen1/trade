#!/usr/bin/env python3
from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import pandas as pd


DEFAULT_DAILY = Path("data/processed/top2000_daily/top2000_daily.csv")
DEFAULT_INDICES = Path("data/market_indices_yfinance_longterm.csv")
OUT_DIR = Path("output")

CASE_STUDY_CODES = [
    "285A",
    "5803",
    "5801",
    "5016",
    "6857",
    "6920",
    "8035",
    "6146",
    "4062",
    "6227",
    "3778",
    "6613",
    "6976",
    "6787",
]

INVERSE_ETF_CODES = {
    "1356",
    "1357",
    "1360",
    "1366",
    "1368",
    "1456",
    "1457",
    "1459",
    "1466",
    "1469",
    "1472",
    "1569",
    "1571",
    "1573",
    "2034",
    "2039",
}

LEVERAGED_ETF_CODES = {
    "1358",
    "1365",
    "1458",
    "1570",
    "1579",
    "2237",
    "243A",
    "2869",
}

BIO_SPECULATIVE_CODES = {
    "2160",
    "2370",
    "2395",
    "3386",
    "3905",
    "4011",
    "4563",
    "4564",
    "4565",
    "4570",
    "4571",
    "4575",
    "4576",
    "4579",
    "4582",
    "4583",
    "4584",
    "4586",
    "4587",
    "4588",
    "4592",
    "4593",
    "4880",
    "4881",
    "4882",
    "4883",
    "4884",
    "4885",
    "4886",
    "4887",
    "4890",
    "4891",
    "4892",
    "4893",
    "4894",
}

THEME_BY_CODE = {
    "285A": ["半導体", "メモリ", "データセンター"],
    "5803": ["電線", "データセンター", "電力インフラ", "銅"],
    "5801": ["電線", "電力インフラ", "銅"],
    "5016": ["銅", "半導体材料"],
    "6857": ["半導体", "AI", "半導体製造装置"],
    "6920": ["半導体", "半導体製造装置"],
    "8035": ["半導体", "AI", "半導体製造装置"],
    "6146": ["半導体", "AI", "半導体製造装置"],
    "4062": ["半導体材料", "半導体"],
    "6227": ["半導体", "AI", "半導体製造装置"],
    "3778": ["AI", "データセンター"],
    "6613": ["半導体", "量子"],
    "6976": ["半導体", "蓄電池"],
    "6787": ["半導体", "AI"],
}

THEME_KEYWORDS = {
    "AI": ["AI", "人工知能"],
    "半導体": ["半導体", "アドバンテスト", "レーザーテック", "東京エレクトロン", "ディスコ"],
    "メモリ": ["キオクシア", "メモリ"],
    "半導体製造装置": ["製造装置", "アドバンテスト", "レーザーテック", "東京エレクトロン", "ディスコ", "AIメカ"],
    "半導体材料": ["イビデン", "材料", "JX金属"],
    "電線": ["フジクラ", "古河電気", "電線"],
    "データセンター": ["さくら", "データセンター"],
    "電力インフラ": ["電力", "インフラ"],
    "ロボット": ["ロボット"],
    "FA": ["FA", "ファナック", "安川"],
    "銅": ["銅", "フジクラ", "古河電気", "JX金属"],
    "防衛": ["防衛", "重工"],
    "宇宙": ["宇宙"],
    "量子": ["量子", "QDレーザ"],
    "蓄電池": ["蓄電池", "太陽誘電"],
    "原子力": ["原子力"],
}

REPORT_COLUMNS = [
    "code",
    "name",
    "easy_trend_score",
    "action",
    "theme",
    "close",
    "buy_reason",
    "danger_reason",
    "trend_strength",
    "easy_score",
    "money_flow_score",
    "relative_strength_score",
    "theme_score",
    "range_flag",
    "value_ratio",
    "volume_ratio",
    "rel20",
    "rel60",
    "ret5",
    "ret20",
    "ret60",
    "recommended_lot_5k",
    "recommended_lot_10k",
    "max_loss_estimate",
    "exit_rule",
]


V2_REPORT_COLUMNS = REPORT_COLUMNS + [
    "instrument_type",
    "v2_action",
    "v2_filter_reason",
    "ma25_deviation_pct",
    "ma75_deviation_pct",
    "theme_etf_flag",
    "leveraged_etf_flag",
    "inverse_etf_flag",
    "small_growth_high_vol_flag",
    "special_watch_flag",
]

# Grade並び順の正。S > A > B > C > D > X。sort_valuesで文字列を直接ソートしないこと。
GRADE_RANK = {"S": 0, "A": 1, "B": 2, "C": 3, "D": 4, "X": 5}

# 実運用の出口ルールとロット計算を一致させるための基準損切り率。
TREND_STOP_PCT = 0.15
TREND_TAKE_PCT = 0.25
MONSTER_STOP_PCT = 0.20
MONSTER_TAKE_PCT = 0.30
LOT_UNIT_NOTE = "単元未満株前提"
RISK_TIER_LOSSES = {
    0: {"normal": 10_000, "main": 20_000, "monster": 30_000},
    1: {"normal": 20_000, "main": 40_000, "monster": 50_000},
    2: {"normal": 30_000, "main": 60_000, "monster": 80_000},
}

# 分割/併合検知: 2:1分割(比率0.5)・3:1分割(0.33)・株式併合を捕捉する。
# TSEの値幅制限では1日で±45%超は通常起こらないため、閾値は1.5倍/0.55倍とする。
SPLIT_UP_RATIO = 1.5
SPLIT_DOWN_RATIO = 0.55
# 未来リターン(最大80営業日)と移動平均(最大75日)が汚染される範囲をtaintとする。
SPLIT_TAINT_BEFORE = 85
SPLIT_TAINT_AFTER = 75

EXPECTANCY_COLUMNS = [
    "expectancy_grade",
    "historical_match_count",
    "high_similarity_count",
    "medium_similarity_count",
    "avg_return_5d",
    "avg_return_10d",
    "avg_return_20d",
    "avg_return_40d",
    "median_return_20d",
    "win_rate_20d",
    "plus5_rate",
    "plus10_rate",
    "plus20_rate",
    "minus5_rate",
    "minus8_rate",
    "avg_mfe_20d",
    "avg_mae_20d",
    "avg_days_to_plus10",
    "avg_days_to_minus8",
    "pf_20d",
    "max_gain_case",
    "max_loss_case",
    "similar_examples",
    "expectancy_comment",
]


def grade_sort_key(value: object) -> int:
    """Grade文字列を並び順(小さいほど上位)へ変換する。未知値は最後尾。"""
    return GRADE_RANK.get(str(value), 9)


def grade_order_series(values: pd.Series) -> pd.Series:
    return values.map(grade_sort_key)


def market_regime(df: pd.DataFrame) -> dict[str, dict[str, object]]:
    """TOPIX/日経の25日線位置と25日線傾きを返す。候補判定には使わない表示用。"""
    if df.empty:
        return {}
    work = df.copy()
    if "date" in work.columns:
        work["date"] = pd.to_datetime(work["date"], errors="coerce")
        work = work.sort_values("date")
    out: dict[str, dict[str, object]] = {}
    for key, label in [("topix", "TOPIX"), ("nikkei", "日経")]:
        close_col = f"{key}_close"
        ma_col = f"{key}_ma25"
        if close_col not in work.columns:
            continue
        close = pd.to_numeric(work[close_col], errors="coerce")
        if ma_col in work.columns:
            ma25 = pd.to_numeric(work[ma_col], errors="coerce")
        else:
            ma25 = close.rolling(25, min_periods=25).mean()
        valid = pd.DataFrame({"close": close, "ma25": ma25}).dropna()
        if valid.empty:
            out[key] = {
                "label": label,
                "close": None,
                "ma25": None,
                "above_ma25": None,
                "ma25_slope_positive": None,
            }
            continue
        latest = valid.iloc[-1]
        prev_ma = valid["ma25"].iloc[-2] if len(valid) >= 2 else latest["ma25"]
        out[key] = {
            "label": label,
            "close": float(latest["close"]),
            "ma25": float(latest["ma25"]),
            "above_ma25": bool(latest["close"] >= latest["ma25"]),
            "ma25_slope_positive": bool(latest["ma25"] >= prev_ma),
        }
    return out


def _forward_pf(returns: pd.Series) -> float | None:
    values = pd.to_numeric(returns, errors="coerce").dropna()
    wins = values[values > 0].sum()
    losses = -values[values < 0].sum()
    if losses == 0:
        return None if wins == 0 else float("inf")
    return float(wins / losses)


def _current_losing_streak(returns: pd.Series) -> int:
    streak = 0
    for value in reversed(pd.to_numeric(returns, errors="coerce").dropna().tolist()):
        if value < 0:
            streak += 1
        else:
            break
    return streak


def current_risk_tier(forward_log: pd.DataFrame | str | Path | None) -> tuple[int, str]:
    """フォワード実績だけから現在のEarned Riskティアを返す。手動昇格経路は持たない。"""
    if forward_log is None:
        return 0, "実績蓄積中 0/20件"
    if isinstance(forward_log, (str, Path)):
        path = Path(forward_log)
        if not path.exists():
            return 0, "実績蓄積中 0/20件"
        df = pd.read_csv(path, dtype={"code": str})
    else:
        df = forward_log.copy()
    if df.empty or "status" not in df.columns:
        return 0, "実績蓄積中 0/20件"
    exit_reason = df["exit_reason"] if "exit_reason" in df.columns else pd.Series([""] * len(df), index=df.index)
    closed = df[(df["status"].eq("closed")) & (~exit_reason.eq("data_anomaly"))].copy()
    if "return_pct" not in closed.columns:
        return 0, "実績蓄積中 0/20件"
    closed["return_pct"] = pd.to_numeric(closed["return_pct"], errors="coerce")
    closed = closed.dropna(subset=["return_pct"])
    if "exit_date" in closed.columns:
        closed = closed.sort_values(["exit_date", "entry_date", "code"], kind="mergesort")
    n = int(len(closed))
    if n < 20:
        return 0, f"実績蓄積中 {n}/20件"
    pf_all = _forward_pf(closed["return_pct"])
    tier = 0
    if n >= 40 and pf_all is not None and pf_all >= 2.0:
        tier = 2
    elif n >= 20 and pf_all is not None and pf_all >= 1.5:
        tier = 1
    recent20_pf = _forward_pf(closed["return_pct"].tail(20))
    losing_streak = _current_losing_streak(closed["return_pct"])
    downgrade_reason = ""
    if recent20_pf is not None and recent20_pf < 1.0:
        downgrade_reason = f"直近20件PF {recent20_pf:.2f}"
    elif losing_streak >= 5:
        downgrade_reason = f"直近の連敗 {losing_streak}"
    if downgrade_reason:
        tier = max(0, tier - 1)
        return tier, f"{downgrade_reason}により降格(クローズ{n}件 / PF{pf_all:.2f} / 直近20件PF{recent20_pf:.2f})"
    recent_text = "∞" if recent20_pf == float("inf") else f"{recent20_pf:.2f}" if recent20_pf is not None else "-"
    pf_text = "∞" if pf_all == float("inf") else f"{pf_all:.2f}" if pf_all is not None else "-"
    return tier, f"クローズ{n}件 / PF{pf_text} / 直近20件PF{recent_text}"


def fixed_stop_lot(close: object, max_loss_yen: int, stop_pct: float) -> tuple[str, int, float]:
    """出口ルールの損切り率と一致するロット計算。

    株数 = 最大損失額 ÷ (買値 × 損切り率)。
    1株でも最大損失額を超える場合は見送り(shares=0)を返す。
    """
    c = safe_float(close)
    if c <= 0 or stop_pct <= 0:
        return "-", 0, 0.0
    loss_per_share = c * stop_pct
    shares = int(max_loss_yen // loss_per_share)
    if shares < 1:
        return f"見送り(1株の想定損失{loss_per_share:,.0f}円が予算超過)", 0, loss_per_share
    return f"{shares}株({LOT_UNIT_NOTE})", shares, loss_per_share


def safe_float(value: object, default: float = 0.0) -> float:
    if value is None:
        return default
    try:
        if pd.isna(value):
            return default
    except TypeError:
        pass
    if value == "":
        return default
    return float(value)


def md_table(headers: list[str], rows: Iterable[Iterable[object]]) -> str:
    out = ["| " + " | ".join(headers) + " |", "| " + " | ".join(["---"] * len(headers)) + " |"]
    for row in rows:
        out.append("| " + " | ".join(str(x).replace("|", "\\|") for x in row) + " |")
    return "\n".join(out)


def pct(value: object, digits: int = 2) -> str:
    if value is None or pd.isna(value):
        return "-"
    if value == "":
        return "-"
    return f"{float(value):.{digits}f}%"


def num(value: object, digits: int = 2) -> str:
    if value is None or pd.isna(value):
        return "-"
    if value == "":
        return "-"
    return f"{float(value):,.{digits}f}".rstrip("0").rstrip(".")


def yen(value: object) -> str:
    if value is None or value == "" or pd.isna(value):
        return "-"
    return f"{float(value):,.0f}円"


def step_score(value: object, levels: list[tuple[float, int]]) -> int:
    v = safe_float(value, math.nan)
    if math.isnan(v):
        return 0
    score = 0
    for threshold, points in levels:
        if v >= threshold:
            score = points
    return score


def load_daily(path: Path = DEFAULT_DAILY) -> pd.DataFrame:
    df = pd.read_csv(path, dtype={"code": str}, parse_dates=["date"], low_memory=False)
    required = {"date", "code", "name", "open", "high", "low", "close", "volume"}
    missing = required - set(df.columns)
    if missing:
        raise ValueError(f"missing columns: {sorted(missing)}")
    df = df.dropna(subset=["date", "code", "open", "high", "low", "close", "volume"]).copy()
    df["code"] = df["code"].astype(str)
    for col in ["open", "high", "low", "close", "volume"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df[(df["close"] > 0) & (df["volume"] >= 0)].copy()
    return df.sort_values(["code", "date"]).reset_index(drop=True)


def _entry_plus3_days(close: pd.Series, high: pd.Series) -> pd.Series:
    values: list[float] = []
    closes = close.to_numpy()
    highs = high.to_numpy()
    for i in range(len(close)):
        found = math.nan
        for j in range(i + 1, min(i + 11, len(close))):
            if highs[j] >= closes[i] * 1.03:
                found = j - i
                break
        values.append(found)
    return pd.Series(values, index=close.index).shift(10).rolling(20, min_periods=5).mean()


def _avg_recovery_days(close: pd.Series) -> pd.Series:
    down = close.diff() < 0
    recovery_days = []
    streak = 0
    for is_down, diff in zip(down.fillna(False), close.diff().fillna(0)):
        if is_down:
            streak += 1
            recovery_days.append(math.nan)
        elif streak > 0 and diff > 0:
            recovery_days.append(streak)
            streak = 0
        else:
            recovery_days.append(math.nan)
            streak = 0
    return pd.Series(recovery_days, index=close.index).rolling(20, min_periods=3).mean()


def add_features(daily: pd.DataFrame, indices_path: Path = DEFAULT_INDICES) -> pd.DataFrame:
    frames: list[pd.DataFrame] = []
    for _, g in daily.groupby("code", sort=False):
        x = g.sort_values("date").copy()
        close = x["close"].astype(float)
        high = x["high"].astype(float)
        low = x["low"].astype(float)
        open_ = x["open"].astype(float)
        volume = x["volume"].astype(float)
        value = close * volume
        x["value"] = value
        x["prev_close"] = close.shift(1)
        x["ma25"] = close.rolling(25).mean()
        x["ma75"] = close.rolling(75).mean()
        x["ma25_slope_pct"] = (x["ma25"] / x["ma25"].shift(5) - 1) * 100
        x["ma75_slope_pct"] = (x["ma75"] / x["ma75"].shift(10) - 1) * 100
        x["high20_prev"] = high.shift(1).rolling(20).max()
        x["high60_prev"] = high.shift(1).rolling(60).max()
        x["low20"] = low.rolling(20).min()
        x["high20"] = high.rolling(20).max()
        x["high60"] = high.rolling(60).max()
        x["year"] = x["date"].dt.year
        x["ytd_high_prev"] = x.groupby("year")["high"].transform(lambda s: s.shift(1).cummax())
        x["break20"] = close > x["high20_prev"]
        x["break60"] = close > x["high60_prev"]
        x["break_ytd"] = close > x["ytd_high_prev"]
        x["ret1"] = close.pct_change() * 100
        x["ret5"] = close.pct_change(5) * 100
        x["ret20"] = close.pct_change(20) * 100
        x["ret60"] = close.pct_change(60) * 100
        x["volume_avg20"] = volume.shift(1).rolling(20).mean()
        x["value_avg20"] = value.shift(1).rolling(20).mean()
        x["value_avg5"] = value.shift(1).rolling(5).mean()
        x["volume_ratio"] = volume / x["volume_avg20"]
        x["value_ratio"] = value / x["value_avg20"]
        x["value_trend_ratio"] = x["value_avg5"] / x["value_avg20"]
        x["bullish"] = close > open_
        x["up_day"] = close > close.shift(1)
        x["range_abs"] = (high - low).replace(0, pd.NA)
        x["close_position"] = (close - low) / x["range_abs"]
        x["upper_shadow_pct"] = (high - pd.concat([open_, close], axis=1).max(axis=1)) / close * 100
        x["gap_pct"] = (open_ / x["prev_close"] - 1) * 100
        x["bullish_rate20"] = x["bullish"].rolling(20).mean()
        x["up_day_rate20"] = x["up_day"].rolling(20).mean()
        x["above_ma25_rate20"] = (close > x["ma25"]).rolling(20).mean()
        x["ma25_break_count20"] = (close < x["ma25"]).rolling(20).sum()
        x["higher_high_count20"] = (high > high.shift(1)).rolling(20).sum()
        x["higher_low_count20"] = (low > low.shift(1)).rolling(20).sum()
        x["pullback_from_high20_pct"] = (close / x["high20"] - 1) * 100
        x["drawdown20_pct"] = (close / close.rolling(20).max() - 1) * 100
        x["avg_recovery_days20"] = _avg_recovery_days(close)
        x["down_next_rebound_rate20"] = ((close.shift(1) < close.shift(2)) & (close > open_)).rolling(20).mean()
        x["entry_plus3_avg_days"] = _entry_plus3_days(close, high)
        x["up_volume_avg20"] = volume.where(x["up_day"]).rolling(20).mean()
        x["down_volume_avg20"] = volume.where(~x["up_day"]).rolling(20).mean()
        x["up_down_volume_ratio"] = x["up_volume_avg20"] / x["down_volume_avg20"]
        x["recent_break"] = (x["break20"] | x["break60"] | x["break_ytd"]).rolling(10).max().fillna(False).astype(bool)
        x["hold_after_break"] = x["recent_break"] & (close >= x["high20"] * 0.92) & (close >= x["ma25"] * 0.98)
        x["range20_pct"] = (x["high20"] / x["low20"] - 1) * 100
        x["zero_volume_count20"] = (volume <= 0).rolling(20).sum()
        # 2:1分割(≈0.5)・3:1分割(≈0.33)・株式併合を含む未調整の価格段差を検知する。
        x["bad_price_adjustment"] = ((high / x["prev_close"]) >= SPLIT_UP_RATIO) | (
            (low / x["prev_close"]) <= SPLIT_DOWN_RATIO
        )
        event = x["bad_price_adjustment"].fillna(False).astype(int)
        taint_after = event.rolling(SPLIT_TAINT_AFTER + 1, min_periods=1).max()
        taint_before = event[::-1].rolling(SPLIT_TAINT_BEFORE + 1, min_periods=1).max()[::-1]
        # 段差の前後は未来リターン・移動平均が汚染されるため、期待値プール等から除外できるよう印を付ける。
        x["split_taint"] = (taint_after > 0) | (taint_before > 0)
        x["volatility20_pct"] = close.pct_change().rolling(20).std() * 100
        x["full_reversal_after_rise"] = (x["ret5"] < -8) & x["recent_break"]
        x["range_flag"] = (
            (x["ret60"].abs() < 8)
            & (x["ma25_slope_pct"].abs() < 1.5)
            & (x["ma75_slope_pct"].abs() < 2.0)
            & (x["higher_high_count20"] < 9)
            & (x["higher_low_count20"] < 9)
            & (~x["break20"])
            & (x["volatility20_pct"] < 2.0)
        )
        frames.append(x)
    out = pd.concat(frames, ignore_index=True)
    return add_relative_features(out, indices_path)


def add_relative_features(df: pd.DataFrame, indices_path: Path = DEFAULT_INDICES) -> pd.DataFrame:
    out = df.copy()
    if indices_path.exists():
        idx = pd.read_csv(indices_path, parse_dates=["date"])
        cols = ["date", "topix_ret20_pct", "nikkei_ret20_pct"]
        if "topix_close" in idx.columns:
            idx["topix_ret60_pct"] = idx["topix_close"].pct_change(60) * 100
        if "nikkei_close" in idx.columns:
            idx["nikkei_ret60_pct"] = idx["nikkei_close"].pct_change(60) * 100
        cols += [c for c in ["topix_ret60_pct", "nikkei_ret60_pct"] if c in idx.columns]
        out = out.merge(idx[cols], on="date", how="left")
    else:
        out["topix_ret20_pct"] = 0.0
        out["topix_ret60_pct"] = 0.0
        out["nikkei_ret20_pct"] = 0.0
        out["nikkei_ret60_pct"] = 0.0
    out["rel20"] = out["ret20"] - out.get("topix_ret20_pct", 0)
    out["rel60"] = out["ret60"] - out.get("topix_ret60_pct", 0)
    out["nikkei_rel20"] = out["ret20"] - out.get("nikkei_ret20_pct", 0)
    return out


def instrument_type(code: object, name: object) -> str:
    code_s = str(code)
    text = str(name)
    etf_words = ["ETF", "ＥＴＦ", "投信", "上場投信", "上場インデックス", "NEXT FUNDS", "ＮＥＸＴ", "MAXIS", "ＭＡＸＩＳ", "グローバルＸ", "ETN", "ＥＴＮ"]
    inverse_words = ["インバース", "ダブルインバース", "ベア", "弱気", "-1倍", "-2倍", "マイナス"]
    leveraged_words = ["レバレッジ", "ブル", "2倍", "２倍", "ダブルブル"]
    if code_s in INVERSE_ETF_CODES or any(w in text for w in inverse_words):
        return "inverse_etf"
    if code_s in LEVERAGED_ETF_CODES or ("ETF" in text and any(w in text for w in leveraged_words)):
        return "leveraged_etf"
    if any(w in text for w in etf_words):
        return "theme_etf"
    return "individual_stock"


def special_watch_flag(code: object, name: object) -> bool:
    text = str(name)
    return str(code) in BIO_SPECULATIVE_CODES or any(w in text for w in ["バイオ", "創薬", "メディシ", "キャンバス", "ヘッドウォータース"])


def add_v2_filter_columns(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    if "instrument_type" not in out.columns:
        out["instrument_type"] = [instrument_type(c, n) for c, n in zip(out["code"], out["name"])]
    out["inverse_etf_flag"] = out["instrument_type"].eq("inverse_etf")
    out["leveraged_etf_flag"] = out["instrument_type"].eq("leveraged_etf")
    out["theme_etf_flag"] = out["instrument_type"].eq("theme_etf")
    out["special_watch_flag"] = [special_watch_flag(c, n) for c, n in zip(out["code"], out["name"])]
    out["ma25_deviation_pct"] = (out["close"].astype(float) / out["ma25"].astype(float) - 1) * 100
    out["ma75_deviation_pct"] = (out["close"].astype(float) / out["ma75"].astype(float) - 1) * 100
    out["small_growth_high_vol_flag"] = (
        out["instrument_type"].eq("individual_stock")
        & (out["volatility20_pct"].fillna(0) >= 4.0)
        & (out["value_avg20"].fillna(0) < 800_000_000)
        & ((out["ret20"].fillna(0) >= 25) | (out["ret5"].fillna(0) >= 15))
    )
    return out


def apply_v2_filters(df: pd.DataFrame, stage: str = "etf_split") -> pd.DataFrame:
    out = add_v2_filter_columns(df)
    out["v2_action"] = out["action"]
    out["v2_filter_reason"] = ""

    def append_reason(mask: pd.Series, reason: str) -> None:
        current = out.loc[mask, "v2_filter_reason"].astype(str)
        out.loc[mask, "v2_filter_reason"] = current.where(current.eq(""), current + "、") + reason

    inv = out["inverse_etf_flag"]
    out.loc[inv, "v2_action"] = "excluded_inverse_etf"
    append_reason(inv, "インバースETF除外")

    if stage in {"leveraged_split", "overheat", "candle", "etf_split"}:
        lev = out["leveraged_etf_flag"] & ~inv
        out.loc[lev, "v2_action"] = "leveraged_etf_watch"
        append_reason(lev, "レバレッジETFは別枠")

    if stage in {"overheat", "candle", "etf_split"}:
        overheat = (
            ~inv
            & ~out["leveraged_etf_flag"]
            & (
                (out["ma25_deviation_pct"].fillna(0) >= 25)
                | (out["ret5"].fillna(0) >= 30)
                | (out["ret20"].fillna(0) >= 80)
            )
        )
        out.loc[overheat & out["v2_action"].isin(["buy_candidate", "strong_watch"]), "v2_action"] = "wait_pullback"
        append_reason(overheat, "急騰過熱は押し目待ち")

    if stage in {"candle", "etf_split"}:
        long_upper = (out["upper_shadow_pct"].fillna(0) >= 4) & (out["close_position"].fillna(1) <= 0.55)
        gap_bear = (out["gap_pct"].fillna(0) >= 3) & (out["close"].astype(float) < out["open"].astype(float))
        weak_after_value_spike = (out["value_ratio"].fillna(0) >= 2.5) & (out["close_position"].fillna(1) <= 0.45)
        peakout = out["small_growth_high_vol_flag"] & (out["volume_ratio"].fillna(0) < 0.8) & (out["ret5"].fillna(0) < 0)
        avoid = ~inv & ~out["leveraged_etf_flag"] & (long_upper | gap_bear | weak_after_value_spike | peakout)
        out.loc[avoid, "v2_action"] = "avoid"
        append_reason(avoid & long_upper, "長い上ヒゲ")
        append_reason(avoid & gap_bear, "ギャップアップ陰線")
        append_reason(avoid & weak_after_value_spike, "売買代金急増後に終値が弱い")
        append_reason(avoid & peakout, "小型材料株で出来高ピークアウト")
        low_close = ~avoid & (out["close_position"].fillna(1) <= 0.30)
        out.loc[low_close, "easy_trend_score"] = (out.loc[low_close, "easy_trend_score"].astype(float) - 3).clip(lower=0)
        append_reason(low_close, "終値安値寄り減点")
        special = out["special_watch_flag"] & ~inv & ~out["leveraged_etf_flag"]
        out.loc[special, "v2_action"] = "special_watch"
        append_reason(special, "バイオ/赤字材料株は別枠")

    if stage == "etf_split":
        etf = out["theme_etf_flag"] & out["v2_action"].isin(["buy_candidate", "strong_watch", "wait_pullback"])
        out.loc[etf, "v2_action"] = "theme_etf_watch"
        append_reason(etf, "テーマETFは本体ランキングから分離")

    out.loc[out["v2_filter_reason"].eq(""), "v2_filter_reason"] = "-"
    return out


def detect_themes(code: str, name: str) -> list[str]:
    themes = list(THEME_BY_CODE.get(str(code), []))
    text = str(name)
    for theme, keywords in THEME_KEYWORDS.items():
        if any(k in text for k in keywords) and theme not in themes:
            themes.append(theme)
    return themes


def danger_reasons(row: pd.Series) -> list[str]:
    reasons: list[str] = []
    if bool(row.get("range_flag", False)):
        reasons.append("レンジ判定")
    if safe_float(row.get("ma25_break_count20")) >= 6:
        reasons.append("25日線を何度も割る")
    if safe_float(row.get("close")) < safe_float(row.get("ma75")):
        reasons.append("75日線下")
    if bool(row.get("full_reversal_after_rise", False)):
        reasons.append("高値更新後に全戻し")
    if safe_float(row.get("upper_shadow_pct")) >= 4 and safe_float(row.get("close_position"), 1) <= 0.55:
        reasons.append("長い上ヒゲ")
    if safe_float(row.get("close_position"), 1) <= 0.30:
        reasons.append("終値が安値寄り")
    if safe_float(row.get("gap_pct")) >= 3 and safe_float(row.get("close")) < safe_float(row.get("open")):
        reasons.append("ギャップアップ陰線")
    if safe_float(row.get("volume_ratio")) >= 2.5 and safe_float(row.get("ret1")) <= 1:
        reasons.append("出来高急増後に上がらない")
    if safe_float(row.get("ret1")) >= 15:
        reasons.append("当日+15%以上")
    if safe_float(row.get("ret5")) >= 40:
        reasons.append("直近5日+40%以上")
    if safe_float(row.get("value_avg20")) < 50_000_000:
        reasons.append("売買代金20日平均5,000万円未満")
    if bool(row.get("bad_price_adjustment", False)):
        reasons.append("分割/価格調整異常")
    if safe_float(row.get("zero_volume_count20")) >= 3:
        reasons.append("出来高ゼロが多い")
    return reasons


def score_row(row: pd.Series) -> dict[str, object]:
    trend = 0
    trend += 4 if bool(row.get("break20", False)) else 0
    trend += 5 if bool(row.get("break60", False)) else 0
    trend += 4 if bool(row.get("break_ytd", False)) else 0
    trend += 3 if safe_float(row.get("close")) > safe_float(row.get("ma25"), math.inf) else 0
    trend += 3 if safe_float(row.get("close")) > safe_float(row.get("ma75"), math.inf) else 0
    trend += 3 if safe_float(row.get("ma25_slope_pct")) > 0 else 0
    trend += 2 if safe_float(row.get("ma75_slope_pct")) > 0 else 0
    trend += step_score(row.get("ret20"), [(5, 1), (10, 2), (18, 3)])
    trend += step_score(row.get("ret60"), [(8, 1), (15, 2), (30, 4)])
    trend += 2 if bool(row.get("hold_after_break", False)) else 0
    trend = min(30, trend)

    easy = 0
    easy += step_score(row.get("bullish_rate20"), [(0.50, 2), (0.60, 3)])
    easy += step_score(row.get("up_day_rate20"), [(0.50, 2), (0.60, 3)])
    easy += step_score(row.get("above_ma25_rate20"), [(0.70, 2), (0.85, 3)])
    easy += 2 if safe_float(row.get("avg_recovery_days20"), 99) <= 2.5 else 0
    pb = safe_float(row.get("pullback_from_high20_pct"))
    easy += 3 if -12 <= pb <= 0 else 0
    easy += 2 if -12 <= pb <= -3 else 0
    easy += step_score(row.get("down_next_rebound_rate20"), [(0.25, 1), (0.35, 2)])
    easy += 2 if safe_float(row.get("drawdown20_pct")) >= -12 else 0
    easy += 2 if bool(row.get("hold_after_break", False)) else 0
    easy += 2 if safe_float(row.get("entry_plus3_avg_days"), 99) <= 4 else 0
    easy += step_score(row.get("higher_high_count20"), [(10, 1), (12, 2)])
    easy += step_score(row.get("higher_low_count20"), [(10, 1), (12, 2)])
    easy = min(25, easy)

    flow = 0
    flow += step_score(row.get("value_avg20"), [(50_000_000, 2), (100_000_000, 4), (500_000_000, 5)])
    flow += step_score(row.get("value_ratio"), [(1.2, 2), (1.5, 4), (2.5, 5)])
    flow += step_score(row.get("volume_ratio"), [(1.2, 2), (1.5, 3), (2.5, 4)])
    flow += step_score(row.get("up_down_volume_ratio"), [(1.05, 2), (1.3, 3)])
    flow += step_score(row.get("value_trend_ratio"), [(1.05, 1), (1.25, 2)])
    flow += 1 if bool(row.get("hold_after_break", False)) and safe_float(row.get("volume_ratio")) >= 1.2 else 0
    flow = min(20, flow)

    relative = 0
    relative += step_score(row.get("rel20"), [(3, 2), (8, 4), (15, 6)])
    relative += step_score(row.get("rel60"), [(5, 2), (15, 4), (30, 5)])
    relative += step_score(row.get("nikkei_rel20"), [(3, 1), (8, 2)])
    relative += 2 if safe_float(row.get("topix_ret20_pct")) < 5 and safe_float(row.get("ret20")) >= 10 else 0
    relative = min(15, relative)

    themes = detect_themes(str(row.get("code")), str(row.get("name")))
    theme_score = min(10, len(themes) * 3 + (2 if themes else 0))

    penalty = 0
    reasons = danger_reasons(row)
    weights = {
        "レンジ判定": 10,
        "25日線を何度も割る": 5,
        "75日線下": 6,
        "高値更新後に全戻し": 6,
        "長い上ヒゲ": 5,
        "終値が安値寄り": 4,
        "ギャップアップ陰線": 5,
        "出来高急増後に上がらない": 4,
        "当日+15%以上": 7,
        "直近5日+40%以上": 8,
        "売買代金20日平均5,000万円未満": 10,
        "分割/価格調整異常": 20,
        "出来高ゼロが多い": 10,
    }
    for reason in reasons:
        penalty += weights.get(reason, 3)
    penalty = min(40, penalty)
    total = max(0, min(100, trend + easy + flow + relative + theme_score - penalty))
    return {
        "easy_trend_score": int(round(total)),
        "trend_strength": int(trend),
        "easy_score": int(easy),
        "money_flow_score": int(flow),
        "relative_strength_score": int(relative),
        "theme_score": int(theme_score),
        "penalty_score": int(penalty),
        "theme": ",".join(themes) if themes else "-",
        "danger_reason": "、".join(reasons) if reasons else "-",
    }


def recommended_lot(close: float, ma25: float, low20: float, max_loss_yen: int) -> tuple[str, float, int]:
    stop_candidates = [close * 0.92]
    if pd.notna(low20) and 0 < low20 < close:
        stop_candidates.append(float(low20) * 0.995)
    if pd.notna(ma25) and 0 < ma25 < close:
        stop_candidates.append(float(ma25) * 0.995)
    valid = [s for s in stop_candidates if close * 0.85 <= s < close * 0.98]
    stop = max(valid) if valid else close * 0.92
    loss_per_share = max(close - stop, close * 0.03)
    shares = int(max_loss_yen // loss_per_share)
    if shares < 1:
        shares = 1
        label = f"単元未満株前提: 1株(想定損失{loss_per_share:,.0f}円)"
    else:
        label = f"{shares}株(単元未満株可)"
    return label, loss_per_share, shares


def classify_row(row: pd.Series, score: dict[str, object]) -> tuple[str, str, str]:
    total = int(score["easy_trend_score"])
    danger = [] if score["danger_reason"] == "-" else str(score["danger_reason"]).split("、")
    has_theme = score["theme"] != "-"
    strong_trend = int(score["trend_strength"]) >= 20 or safe_float(row.get("ret20")) >= 15 or bool(row.get("break60"))
    liquid_100m = safe_float(row.get("value_avg20")) >= 100_000_000
    bad_candle = any(x in danger for x in ["長い上ヒゲ", "終値が安値寄り", "ギャップアップ陰線"])
    overheat = any(x in danger for x in ["当日+15%以上", "直近5日+40%以上"])
    hard_avoid = any(x in danger for x in ["レンジ判定", "売買代金20日平均5,000万円未満", "分割/価格調整異常", "出来高ゼロが多い"])
    if hard_avoid or bad_candle or (not strong_trend and not has_theme):
        return "avoid", "レンジ/危険/流動性不足/トレンド不足のため触らない", "監視対象外"
    if overheat:
        return "wait_pullback", "強いが短期過熱。飛びつかず初押し待ち", "押し目待ち"
    if total >= 80 and (has_theme or strong_trend) and liquid_100m and len(danger) <= 2:
        return "buy_candidate", "強トレンド・資金流入・触りやすさが揃う。最大損失から株数を逆算", "実弾候補"
    if 70 <= total <= 79 and strong_trend:
        return "strong_watch", "トレンドは強いが買い条件未達。タイミング待ち", "強監視"
    if strong_trend:
        return "wait_pullback", "強いがスコア/足型/押し目条件待ち", "押し目待ち"
    return "avoid", "テーマなし・トレンドなし", "監視対象外"


def build_scored_frame(features: pd.DataFrame) -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    for row in features.itertuples(index=False):
        s = pd.Series(row._asdict())
        score = score_row(s)
        action, buy_reason, category = classify_row(s, score)
        close = safe_float(s["close"])
        lot5, loss_per_share, shares5 = recommended_lot(close, safe_float(s.get("ma25"), math.nan), safe_float(s.get("low20"), math.nan), 5_000)
        lot10, _, shares10 = recommended_lot(close, safe_float(s.get("ma25"), math.nan), safe_float(s.get("low20"), math.nan), 10_000)
        out = s.to_dict()
        out.update(score)
        out.update(
            {
                "action": action,
                "buy_reason": buy_reason,
                "category": category,
                "recommended_lot_5k": lot5,
                "recommended_lot_10k": lot10,
                "shares_5k": shares5,
                "shares_10k": shares10,
                "loss_per_share": loss_per_share,
                "max_loss_estimate": round(loss_per_share * shares5, 2),
                "exit_rule": "+10%到達後に建値撤退、または25日線割れ",
            }
        )
        rows.append(out)
    return pd.DataFrame(rows)


def latest_scored(path: Path = DEFAULT_DAILY) -> tuple[pd.Timestamp, pd.DataFrame]:
    daily = load_daily(path)
    features = add_features(daily)
    latest = features["date"].max().normalize()
    latest_features = features[features["date"].dt.normalize().eq(latest)].copy()
    scored = build_scored_frame(latest_features)
    scored = scored.sort_values(
        ["easy_trend_score", "trend_strength", "easy_score", "money_flow_score", "rel20"],
        ascending=[False, False, False, False, False],
    ).reset_index(drop=True)
    scored["rank"] = range(1, len(scored) + 1)
    return latest, scored


@dataclass
class Trade:
    signal_date: pd.Timestamp
    entry_date: pd.Timestamp
    exit_date: pd.Timestamp
    code: str
    name: str
    score: int
    exit_rule: str
    entry: float
    exit: float
    return_pct: float
    mfe_pct: float
    mae_pct: float
    hold_days: int
    hit10: bool
    hit20: bool
    hit30: bool
    hit50: bool
    hit_stop8: bool


def simulate_exit(g: pd.DataFrame, signal_idx: int, exit_rule: str) -> Trade | None:
    if signal_idx + 1 >= len(g):
        return None
    sig = g.iloc[signal_idx]
    entry_row = g.iloc[signal_idx + 1]
    entry = safe_float(entry_row["open"])
    if entry <= 0:
        return None
    max_days = {"Exit A": 30, "Exit B": 40, "Exit C": 40, "Exit D": 60}[exit_rule]
    future = g.iloc[signal_idx + 1 : signal_idx + 1 + max_days].copy()
    if future.empty:
        return None
    exit_price = safe_float(future.iloc[-1]["close"])
    exit_date = pd.Timestamp(future.iloc[-1]["date"])
    hit10 = hit20 = hit30 = hit50 = hit_stop8 = False
    peak = entry
    breakeven_on = False
    for i, r in enumerate(future.itertuples(index=False), start=1):
        high = safe_float(r.high)
        low = safe_float(r.low)
        close = safe_float(r.close)
        peak = max(peak, high)
        hit10 = hit10 or high >= entry * 1.10
        hit20 = hit20 or high >= entry * 1.20
        hit30 = hit30 or high >= entry * 1.30
        hit50 = hit50 or high >= entry * 1.50
        hit_stop8 = hit_stop8 or low <= entry * 0.92
        if exit_rule == "Exit A":
            if high >= entry * 1.10:
                breakeven_on = True
            if breakeven_on and low <= entry:
                exit_price = entry
                exit_date = pd.Timestamp(r.date)
                break
        elif exit_rule == "Exit B":
            if low <= entry * 0.92:
                exit_price = entry * 0.92
                exit_date = pd.Timestamp(r.date)
                break
            if high >= entry * 1.20:
                exit_price = entry * 1.20
                exit_date = pd.Timestamp(r.date)
                break
        elif exit_rule == "Exit C":
            if pd.notna(r.ma25) and close < safe_float(r.ma25):
                exit_price = close
                exit_date = pd.Timestamp(r.date)
                break
        elif exit_rule == "Exit D":
            if low <= peak * 0.90:
                exit_price = peak * 0.90
                exit_date = pd.Timestamp(r.date)
                break
    highs = future["high"].astype(float)
    lows = future["low"].astype(float)
    ret = (exit_price / entry - 1) * 100
    return Trade(
        signal_date=pd.Timestamp(sig["date"]),
        entry_date=pd.Timestamp(entry_row["date"]),
        exit_date=exit_date,
        code=str(sig["code"]),
        name=str(sig["name"]),
        score=int(sig.get("easy_trend_score", 0)),
        exit_rule=exit_rule,
        entry=entry,
        exit=exit_price,
        return_pct=ret,
        mfe_pct=(highs.max() / entry - 1) * 100,
        mae_pct=(lows.min() / entry - 1) * 100,
        hold_days=max(1, (future["date"] <= exit_date).sum()),
        hit10=hit10,
        hit20=hit20,
        hit30=hit30,
        hit50=hit50,
        hit_stop8=hit_stop8,
    )


def profit_factor(returns: pd.Series) -> float:
    wins = returns[returns > 0].sum()
    losses = returns[returns < 0].sum()
    if losses == 0:
        return float("inf") if wins > 0 else 0.0
    return abs(wins / losses)


def max_drawdown(values: pd.Series) -> float:
    if values.empty:
        return 0.0
    equity = values.cumsum()
    peak = equity.cummax()
    return float((equity - peak).min())


def max_consecutive_losses(returns: pd.Series) -> int:
    worst = cur = 0
    for r in returns:
        if r < 0:
            cur += 1
            worst = max(worst, cur)
        else:
            cur = 0
    return worst


def summarize_trades(trades: pd.DataFrame, sizing: str) -> dict[str, object]:
    if trades.empty:
        return {
            "sizing": sizing,
            "count": 0,
            "avg_return_pct": 0,
            "median_return_pct": 0,
            "win_rate_pct": 0,
            "pf": 0,
            "max_dd_yen": 0,
            "max_loss_yen": 0,
            "max_consecutive_losses": 0,
        }
    pnl = trades["pnl_yen"]
    return {
        "sizing": sizing,
        "count": len(trades),
        "avg_return_pct": trades["return_pct"].mean(),
        "median_return_pct": trades["return_pct"].median(),
        "win_rate_pct": (trades["return_pct"] > 0).mean() * 100,
        "pf": profit_factor(pnl),
        "max_dd_yen": max_drawdown(pnl),
        "max_loss_yen": pnl.min(),
        "max_consecutive_losses": max_consecutive_losses(pnl),
        "hit10_rate_pct": trades["hit10"].mean() * 100,
        "hit20_rate_pct": trades["hit20"].mean() * 100,
        "hit30_rate_pct": trades["hit30"].mean() * 100,
        "hit50_rate_pct": trades["hit50"].mean() * 100,
        "stop8_rate_pct": trades["hit_stop8"].mean() * 100,
        "avg_mfe_pct": trades["mfe_pct"].mean(),
        "avg_mae_pct": trades["mae_pct"].mean(),
        "avg_hold_days": trades["hold_days"].mean(),
        "best_trade": trades.sort_values("pnl_yen", ascending=False).iloc[0]["code"],
        "worst_trade": trades.sort_values("pnl_yen").iloc[0]["code"],
    }


def apply_sizing(trades: pd.DataFrame, sizing: str) -> pd.DataFrame:
    out = trades.copy()
    if sizing == "最大損失5,000円":
        out["shares"] = (5_000 // (out["entry"] * 0.08)).clip(lower=1)
    elif sizing == "最大損失1万円":
        out["shares"] = (10_000 // (out["entry"] * 0.08)).clip(lower=1)
    elif sizing == "最大損失2万円":
        out["shares"] = (20_000 // (out["entry"] * 0.08)).clip(lower=1)
    elif sizing == "10万円固定":
        out["shares"] = (100_000 // out["entry"]).clip(lower=1)
    elif sizing == "20万円固定":
        out["shares"] = (200_000 // out["entry"]).clip(lower=1)
    else:
        out["shares"] = 100
    out["pnl_yen"] = (out["exit"] - out["entry"]) * out["shares"]
    return out
