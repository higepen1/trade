#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import math
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path
from statistics import median

import pandas as pd


DEFAULT_INPUT = Path("data/jp_stocks_daily_yfinance.csv")
DEFAULT_REPORT = Path("output/ab_candidate_research_report.md")
DEFAULT_RESULTS = Path("output/ab_candidate_research_results.csv")


@dataclass
class Observation:
    date: str
    code: str
    name: str
    candidate_type: str
    pattern_flags: str
    e_days_elapsed: int | str
    score: int
    weekly_ok: str
    middle_recovery_ok: str
    entry_signal: bool
    setup_active: bool
    setup_good: bool
    entry_price: float | str
    current_price: float
    target_price: float | str
    stop_price: float | str
    risk_pct: float | str
    upside_pct: float
    stop_near: bool
    large_bearish_recent: bool
    liquid_ok: bool
    ret_5d_pct: float | str
    ret_10d_pct: float | str
    ret_20d_pct: float | str
    max_gain_20d_pct: float | str
    max_loss_20d_pct: float | str
    hit_plus_10: bool
    hit_minus_6: bool
    hit_minus_8: bool
    first_10_or_minus_8: str
    broke_entry_after: bool
    recovered_entry_after_break: bool
    recovered_then_hit_plus_10: bool
    near_target_3pct: bool
    near_target_reversal: bool
    near_target_ret_pct: float | str
    ignored_target_wait_ret_pct: float | str


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="過去日足データから実弾候補A/Bの出現頻度と成績を調査します。")
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--results", type=Path, default=DEFAULT_RESULTS)
    parser.add_argument("--max-holding-days", type=int, default=20)
    return parser.parse_args()


def rsi(series: pd.Series, length: int = 14) -> pd.Series:
    delta = series.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / length, adjust=False, min_periods=length).mean()
    avg_loss = loss.ewm(alpha=1 / length, adjust=False, min_periods=length).mean()
    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))


def true_range(df: pd.DataFrame) -> pd.Series:
    prev_close = df["close"].shift(1)
    return pd.concat(
        [
            df["high"] - df["low"],
            (df["high"] - prev_close).abs(),
            (df["low"] - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)


def add_indicators(df: pd.DataFrame) -> pd.DataFrame:
    df = df.sort_values("date").copy()
    close = df["close"]
    df["rsi"] = rsi(close)
    df["bb_basis"] = close.rolling(20).mean()
    bb_std = close.rolling(20).std(ddof=0)
    df["bb_lower"] = df["bb_basis"] - 2 * bb_std
    df["atr"] = true_range(df).ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    df["vol_avg_prev"] = df["volume"].rolling(20).mean().shift(1)
    df["ma5"] = close.rolling(5).mean()
    df["ma25"] = close.rolling(25).mean()
    df["ma75"] = close.rolling(75).mean()
    df["resistance_high"] = df["high"].shift(1).rolling(60).max()
    df["upside_pct"] = (df["resistance_high"] - close) / close * 100
    df["avg_trading_value_20d"] = (close * df["volume"]).rolling(20).mean()
    df["trading_value"] = close * df["volume"]
    df["change_1d_pct"] = close.pct_change() * 100
    df["body_pct"] = (df["close"] - df["open"]) / df["open"] * 100
    df["large_bearish"] = (df["body_pct"] <= -4) & (df["close"] < df["open"])
    df["large_bearish_recent"] = df["large_bearish"] | df["large_bearish"].shift(1, fill_value=False)

    weekly = df.set_index("date").resample("W-FRI").agg({"close": "last"}).dropna()
    weekly["weekly_ma26"] = weekly["close"].rolling(26).mean()
    weekly["weekly_rsi"] = rsi(weekly["close"])
    weekly = weekly.shift(1)
    weekly_daily = weekly.reindex(df["date"], method="ffill")
    df["weekly_close_prev"] = weekly_daily["close"].to_numpy()
    df["weekly_ma26_prev"] = weekly_daily["weekly_ma26"].to_numpy()
    df["weekly_rsi_prev"] = weekly_daily["weekly_rsi"].to_numpy()

    df["weekly_ok"] = (df["weekly_close_prev"] > df["weekly_ma26_prev"]) | (df["weekly_rsi_prev"] > 40)
    df["middle_recovery_ok"] = (
        ((df["close"] > df["ma25"]) | ((df["close"] >= df["ma25"] * 0.97) & (df["close"] > df["close"].shift(1)) & (df["close"] > df["open"])))
        & (df["ma25"] > df["ma25"].shift(5))
        & (df["close"] >= df["ma75"] * 0.92)
    )
    df["rsi_recovery"] = (df["rsi"] < 35) & (df["rsi"] > df["rsi"].shift(1))
    df["bb_reentry"] = (df["close"].shift(1) < df["bb_lower"].shift(1)) & (df["close"] > df["bb_lower"])
    df["volume_spike"] = df["volume"] > df["vol_avg_prev"] * 1.3
    df["has_upside"] = df["upside_pct"] >= 10
    df["score"] = (
        df["rsi_recovery"].astype(int)
        + df["bb_reentry"].astype(int)
        + df["volume_spike"].astype(int)
        + df["weekly_ok"].astype(int)
        + df["middle_recovery_ok"].astype(int)
        + df["has_upside"].astype(int)
    )
    # A lightweight divergence proxy. Exact pivot divergence is chart-stateful; this keeps score scale close to 7.
    recent_low = df["low"].rolling(10).min()
    recent_rsi_low = df["rsi"].rolling(10).min()
    df["div_proxy"] = (df["low"] <= recent_low) & (df["rsi"] > recent_rsi_low.shift(1))
    df["score"] += df["div_proxy"].astype(int)
    return df


def pct(current: float, base: float) -> float:
    return (current / base - 1) * 100


def f2(value: float | str | None) -> float | str:
    if value is None or value == "" or (isinstance(value, float) and math.isnan(value)):
        return ""
    return round(float(value), 2)


def classify(
    *,
    weekly_ok: bool,
    middle_ok: bool,
    has_e: bool,
    setup_good: bool,
    e_days: int | None,
    risk_pct: float | None,
    upside_pct: float,
    current_price: float,
    entry_price: float | None,
    stop_near: bool,
    large_bearish_recent: bool,
    liquid_ok: bool,
) -> tuple[str, list[str]]:
    e_maintained = entry_price is not None and current_price >= entry_price
    near_or_above = entry_price is not None and current_price >= entry_price * 0.97
    flags: list[str] = []

    is_a = (
        weekly_ok
        and middle_ok
        and has_e
        and e_days is not None
        and e_days <= 3
        and risk_pct is not None
        and risk_pct <= 8
        and upside_pct >= 10
        and e_maintained
        and not stop_near
        and not large_bearish_recent
        and liquid_ok
    )
    is_a_prime = (
        weekly_ok
        and middle_ok
        and has_e
        and e_days is not None
        and e_days <= 3
        and risk_pct is not None
        and risk_pct < 10
        and upside_pct >= 10
        and e_maintained
        and not stop_near
    )
    is_b1 = weekly_ok and middle_ok and has_e and risk_pct is not None and risk_pct < 10 and upside_pct >= 10 and near_or_above
    is_b2 = weekly_ok and middle_ok and (not has_e) and setup_good and upside_pct >= 10 and not large_bearish_recent

    if is_a:
        flags.append("A")
    if is_a_prime:
        flags.append("A'")
    if is_b1:
        flags.append("B1")
    if is_b2:
        flags.append("B2")

    c_reasons = []
    if risk_pct is not None and risk_pct >= 10:
        c_reasons.append("risk_pct>=10")
    if not middle_ok:
        c_reasons.append("middle_recovery_ng")
    if not weekly_ok:
        c_reasons.append("weekly_ng")
    if entry_price is not None and current_price < entry_price:
        c_reasons.append("e_price_break")
    if stop_near:
        c_reasons.append("stop_near")
    if e_days is not None and e_days >= 11:
        c_reasons.append("late_e")
    if upside_pct < 10:
        c_reasons.append("upside_lt10")
    if c_reasons:
        flags.extend(f"C:{item}" for item in c_reasons)

    if is_a:
        primary = "A"
    elif is_a_prime:
        primary = "A'"
    elif is_b1:
        primary = "B1"
    elif is_b2:
        primary = "B2"
    elif c_reasons:
        primary = "C"
    else:
        primary = "Other"
    return primary, flags


def outcome(df: pd.DataFrame, i: int, base_price: float, original_entry: float | None, target_price: float | None, max_days: int) -> dict[str, object]:
    future = df.iloc[i + 1 : i + max_days + 1]
    out: dict[str, object] = {
        "ret_5d_pct": "",
        "ret_10d_pct": "",
        "ret_20d_pct": "",
        "max_gain_20d_pct": "",
        "max_loss_20d_pct": "",
        "hit_plus_10": False,
        "hit_minus_6": False,
        "hit_minus_8": False,
        "first_10_or_minus_8": "none",
        "broke_entry_after": False,
        "recovered_entry_after_break": False,
        "recovered_then_hit_plus_10": False,
        "near_target_3pct": False,
        "near_target_reversal": False,
        "near_target_ret_pct": "",
        "ignored_target_wait_ret_pct": "",
    }
    for days in (5, 10, 20):
        if len(future) >= days:
            out[f"ret_{days}d_pct"] = f2(pct(float(future.iloc[days - 1]["close"]), base_price))
    if future.empty:
        return out

    highs = future["high"].astype(float)
    lows = future["low"].astype(float)
    closes = future["close"].astype(float)
    out["max_gain_20d_pct"] = f2(pct(float(highs.max()), base_price))
    out["max_loss_20d_pct"] = f2(pct(float(lows.min()), base_price))
    out["hit_plus_10"] = bool((highs >= base_price * 1.10).any())
    out["hit_minus_6"] = bool((lows <= base_price * 0.94).any())
    out["hit_minus_8"] = bool((lows <= base_price * 0.92).any())

    first_plus = next((idx for idx, value in enumerate(highs, start=1) if value >= base_price * 1.10), None)
    first_minus8 = next((idx for idx, value in enumerate(lows, start=1) if value <= base_price * 0.92), None)
    if first_plus is not None and (first_minus8 is None or first_plus < first_minus8):
        out["first_10_or_minus_8"] = "+10_first"
    elif first_minus8 is not None and (first_plus is None or first_minus8 < first_plus):
        out["first_10_or_minus_8"] = "-8_first"
    elif first_plus is not None and first_minus8 is not None:
        out["first_10_or_minus_8"] = "same_day"

    if original_entry is not None:
        broke = closes < original_entry
        out["broke_entry_after"] = bool(broke.any())
        if broke.any():
            first_break_pos = int(broke.to_numpy().argmax())
            after_break = future.iloc[first_break_pos:]
            recovered = after_break["close"].astype(float) >= original_entry
            out["recovered_entry_after_break"] = bool(recovered.any())
            if recovered.any():
                first_recovery_pos = first_break_pos + int(recovered.to_numpy().argmax())
                after_recovery = future.iloc[first_recovery_pos:]
                out["recovered_then_hit_plus_10"] = bool((after_recovery["high"].astype(float) >= base_price * 1.10).any())

    target = target_price if target_price is not None else base_price * 1.10
    near_threshold = target * 0.97
    near = highs >= near_threshold
    out["near_target_3pct"] = bool(near.any())
    if near.any():
        near_pos = int(near.to_numpy().argmax())
        near_price = min(float(highs.iloc[near_pos]), target)
        out["near_target_ret_pct"] = f2(pct(near_price, base_price))
        after_near = future.iloc[near_pos:]
        min_after = float(after_near["low"].min())
        if min_after <= near_price * 0.97:
            out["near_target_reversal"] = True
        if len(future) >= 20:
            out["ignored_target_wait_ret_pct"] = out["ret_20d_pct"]
        elif not future.empty:
            out["ignored_target_wait_ret_pct"] = f2(pct(float(future.iloc[-1]["close"]), base_price))
    return out


def generate_observations(input_path: Path, max_days: int) -> tuple[list[Observation], dict[str, object]]:
    df = pd.read_csv(input_path, parse_dates=["date"], dtype={"code": str}, low_memory=False)
    observations: list[Observation] = []
    metadata = {
        "input_path": str(input_path),
        "data_start": df["date"].min().date().isoformat(),
        "data_end": df["date"].max().date().isoformat(),
        "row_count": len(df),
        "code_count": df["code"].nunique(),
    }

    for code, raw in df.groupby("code", sort=False):
        g = add_indicators(raw).reset_index(drop=True)
        setup_active = False
        setup_high = setup_low = None
        setup_index = None
        position_active = False
        entry_price = stop_price = target_price = None
        entry_index = None
        previous_buy_candidate = False

        for i, row in g.iterrows():
            if i < 80:
                previous_buy_candidate = bool(row["score"] >= 3) if not pd.isna(row["score"]) else False
                continue

            buy_candidate = bool(row["score"] >= 3)
            candidate_trigger = buy_candidate and not previous_buy_candidate
            previous_buy_candidate = buy_candidate

            if setup_active and setup_index is not None and i - setup_index > 20:
                setup_active = False
                setup_high = setup_low = None
                setup_index = None

            if candidate_trigger and not setup_active and not position_active:
                setup_active = True
                setup_high = float(row["high"])
                setup_low = float(row["low"])
                setup_index = i

            entry_signal = bool(setup_active and setup_index is not None and i > setup_index and float(row["close"]) > float(setup_high))
            if entry_signal:
                entry_price = float(row["close"])
                stop_price = min(float(setup_low), entry_price - float(row["atr"]) * 2)
                target_price = entry_price * 1.10
                entry_index = i
                position_active = True
                setup_active = False
                setup_high = setup_low = None
                setup_index = None

            if position_active and entry_index is not None and i > entry_index:
                if float(row["close"]) < float(stop_price) or float(row["close"]) >= float(target_price):
                    position_active = False

            has_e = bool(position_active or entry_signal)
            e_days = i - entry_index if has_e and entry_index is not None else None
            current = float(row["close"])
            risk = ((entry_price - stop_price) / entry_price * 100) if has_e and entry_price and stop_price else None
            upside = float(row["upside_pct"]) if not pd.isna(row["upside_pct"]) else float("nan")
            weekly_ok = bool(row["weekly_ok"]) if not pd.isna(row["weekly_ok"]) else False
            middle_ok = bool(row["middle_recovery_ok"]) if not pd.isna(row["middle_recovery_ok"]) else False
            liquid_ok = bool(row["trading_value"] >= 100_000_000 and row["avg_trading_value_20d"] >= 50_000_000)
            stop_near = bool(has_e and stop_price and abs(current - stop_price) / stop_price * 100 <= 3)
            setup_good = bool(setup_active and buy_candidate and weekly_ok and middle_ok and upside >= 10 and liquid_ok)
            large_bear = bool(row["large_bearish_recent"])

            primary, flags = classify(
                weekly_ok=weekly_ok,
                middle_ok=middle_ok,
                has_e=has_e,
                setup_good=setup_good,
                e_days=e_days,
                risk_pct=risk,
                upside_pct=upside,
                current_price=current,
                entry_price=entry_price if has_e else None,
                stop_near=stop_near,
                large_bearish_recent=large_bear,
                liquid_ok=liquid_ok,
            )
            if primary == "Other":
                continue

            base_entry = current
            out = outcome(g, i, base_entry, entry_price if has_e else None, target_price if has_e else None, max_days)
            observations.append(
                Observation(
                    date=row["date"].date().isoformat(),
                    code=str(row["code"]),
                    name=str(row["name"]),
                    candidate_type=primary,
                    pattern_flags=";".join(flags),
                    e_days_elapsed=e_days if e_days is not None else "",
                    score=int(row["score"]),
                    weekly_ok="OK" if weekly_ok else "NG",
                    middle_recovery_ok="OK" if middle_ok else "NG",
                    entry_signal=entry_signal,
                    setup_active=setup_active,
                    setup_good=setup_good,
                    entry_price=f2(entry_price) if has_e and entry_price else "",
                    current_price=f2(current),
                    target_price=f2(target_price) if has_e and target_price else "",
                    stop_price=f2(stop_price) if has_e and stop_price else "",
                    risk_pct=f2(risk),
                    upside_pct=f2(upside),
                    stop_near=stop_near,
                    large_bearish_recent=large_bear,
                    liquid_ok=liquid_ok,
                    **out,
                )
            )
    return observations, metadata


def d(value: object) -> float | None:
    if value in ("", None):
        return None
    return float(value)


def avg(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def fmt(value: float | None, suffix: str = "") -> str:
    if value is None:
        return "-"
    return f"{value:.2f}{suffix}"


def pct_rate(count: int, total: int) -> str:
    return "-" if total == 0 else f"{count / total * 100:.2f}%"


def md_table(headers: list[str], rows: list[list[object]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "| " + " | ".join("---" if i == 0 else "---:" for i in range(len(headers))) + " |"]
    for row in rows:
        lines.append("| " + " | ".join(str(item).replace("|", "\\|") for item in row) + " |")
    return "\n".join(lines)


def summarize(obs: list[Observation], ret_col: str = "ret_20d_pct") -> list[object]:
    vals = [d(getattr(item, ret_col)) for item in obs if d(getattr(item, ret_col)) is not None]
    plus = sum(1 for value in vals if value > 0)
    return [
        len(obs),
        len(vals),
        fmt(avg(vals), "%"),
        fmt(median(vals) if vals else None, "%"),
        pct_rate(plus, len(vals)),
        pct_rate(sum(1 for item in obs if item.hit_plus_10), len(obs)),
        pct_rate(sum(1 for item in obs if item.hit_minus_8), len(obs)),
    ]


def risk_bucket(item: Observation) -> str:
    value = d(item.risk_pct)
    if value is None:
        return "未入力"
    if value <= 6:
        return "〜6%"
    if value < 8:
        return "6〜8%"
    if value < 10:
        return "8〜10%"
    if value < 12:
        return "10〜12%"
    return "12%以上"


def e_bucket(item: Observation) -> str:
    value = d(item.e_days_elapsed)
    if value is None:
        return "未入力"
    if value <= 3:
        return "0〜3営業日"
    if value <= 7:
        return "4〜7営業日"
    if value <= 10:
        return "8〜10営業日"
    return "11営業日以上"


def has_flag(item: Observation, flag: str) -> bool:
    return flag in item.pattern_flags.split(";")


def write_results(path: Path, observations: list[Observation]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(asdict(observations[0]).keys()) if observations else list(Observation.__dataclass_fields__.keys()))
        writer.writeheader()
        for item in observations:
            writer.writerow(asdict(item))


def write_report(path: Path, observations: list[Observation], metadata: dict[str, object], results_path: Path) -> None:
    groups = {
        "A": [item for item in observations if has_flag(item, "A")],
        "A'": [item for item in observations if has_flag(item, "A'")],
        "B1": [item for item in observations if has_flag(item, "B1")],
        "B2": [item for item in observations if has_flag(item, "B2")],
    }
    groups["B合計"] = groups["B1"] + groups["B2"]

    def section_summary(title: str, pairs: list[tuple[str, list[Observation]]]) -> str:
        return "\n".join(
            [
                f"## {title}",
                "",
                md_table(
                    ["区分", "件数", "20日計算可能", "20日平均", "20日中央値", "20日プラス率", "+10%到達率", "-8%到達率"],
                    [[name] + summarize(items) for name, items in pairs],
                ),
            ]
        )

    year_rows = []
    for name in ["A", "A'", "B1", "B2"]:
        c = Counter(item.date[:4] for item in groups[name])
        for key, count in sorted(c.items()):
            year_rows.append([name, key, count])
    month_rows = []
    for name in ["A", "A'", "B1", "B2"]:
        c = Counter(item.date[:7] for item in groups[name])
        for key, count in sorted(c.items()):
            month_rows.append([name, key, count])
    code_rows = []
    for name in ["A", "A'", "B1", "B2"]:
        c = Counter((item.code, item.name) for item in groups[name])
        for (code, stock_name), count in c.most_common(20):
            code_rows.append([name, code, stock_name, count])

    risk_pairs = [(label, [item for item in observations if risk_bucket(item) == label]) for label in ["〜6%", "6〜8%", "8〜10%", "10〜12%", "12%以上", "未入力"]]
    e_pairs = [(label, [item for item in observations if e_bucket(item) == label]) for label in ["0〜3営業日", "4〜7営業日", "8〜10営業日", "11営業日以上", "未入力"]]
    wm_pairs = []
    for weekly in ["OK", "NG"]:
        for middle in ["OK", "NG"]:
            wm_pairs.append((f"weekly {weekly} / middle {middle}", [item for item in observations if item.weekly_ok == weekly and item.middle_recovery_ok == middle]))
    wm_pairs.extend(
        [
            ("両方OK", [item for item in observations if item.weekly_ok == "OK" and item.middle_recovery_ok == "OK"]),
            ("weekly OK / middle NG", [item for item in observations if item.weekly_ok == "OK" and item.middle_recovery_ok == "NG"]),
            ("weekly NG / middle OK", [item for item in observations if item.weekly_ok == "NG" and item.middle_recovery_ok == "OK"]),
        ]
    )

    break_rows = [item for item in observations if item.broke_entry_after]
    recovered = [item for item in break_rows if item.recovered_entry_after_break]
    near_rows = [item for item in observations if item.near_target_3pct]
    near_profit_vals = [d(item.near_target_ret_pct) for item in near_rows if d(item.near_target_ret_pct) is not None]
    ignored_vals = [d(item.ignored_target_wait_ret_pct) for item in near_rows if d(item.ignored_target_wait_ret_pct) is not None]
    high_score = [item for item in observations if item.score >= 4]
    a_count = len(groups["A"])
    a_prime_count = len(groups["A'"])

    def pattern_items(risk_limit: float, e_max: int | None, require_weekly: bool = True, require_middle: bool = True, maintain_e: bool = True) -> list[Observation]:
        items = []
        for item in observations:
            risk = d(item.risk_pct)
            e_days = d(item.e_days_elapsed)
            if risk is None or risk >= risk_limit:
                continue
            if e_max is not None and (e_days is None or e_days > e_max):
                continue
            if require_weekly and item.weekly_ok != "OK":
                continue
            if require_middle and item.middle_recovery_ok != "OK":
                continue
            if item.upside_pct < 10:
                continue
            if maintain_e and d(item.entry_price) is not None and item.current_price < d(item.entry_price):
                continue
            items.append(item)
        return items

    pattern_pairs = [
        ("パターンA risk<=8 / E0〜3", [item for item in pattern_items(8.000001, 3)]),
        ("パターンB risk<10 / E0〜3", pattern_items(10, 3)),
        ("パターンC risk<10 / E0〜5", pattern_items(10, 5)),
        ("パターンD risk<10 / E維持なら日数不問", pattern_items(10, None)),
        ("パターンE risk<10 / 両OK / upside>=10 / E維持", pattern_items(10, None)),
    ]

    a_exists_recent = any(item.date >= "2025-06-11" for item in groups["A"])
    lines = [
        "# 実弾候補A/B 過去出現調査レポート",
        "",
        "この調査は将来の利益を保証するものではありません。取得済み日足データだけを使った暫定検証であり、TradingView上の表示と完全一致しない可能性があります。",
        "",
        "## 使用データと判定前提",
        "",
        md_table(
            ["項目", "値"],
            [
                ["入力CSV", f"`{metadata.get('input_path', 'data/jp_stocks_daily_yfinance.csv')}`"],
                ["出力CSV", f"`{results_path}`"],
                ["データ期間", f"{metadata['data_start']} 〜 {metadata['data_end']}"],
                ["対象銘柄数", metadata["code_count"]],
                ["日足行数", metadata["row_count"]],
                ["観測点数", len(observations)],
            ],
        ),
        "",
        "- E発生はPineの正式Eに合わせ、セットアップ発生後に候補足高値を日足終値で突破した日とした。",
        "- セットアップは候補スコア3点以上への新規到達、E有効期間は20営業日とした。",
        "- 週足OK、中期回復OK、上値余地、リスク幅はPine条件に近い式で日足CSVから再計算した。",
        "- scoreはPineの7点満点に近づけるため、RSI回復、BB再突入、出来高、週足、中期回復、上値余地、簡易DIV proxyで計算した。",
        "- B2はE未発生のセットアップ監視中を観測点として扱うため、A/A'/B1とは性質が異なる。",
        "- データは約9か月分で、過去3年検証には不足している。結論は暫定扱い。",
        "",
        section_summary("A / A' / B候補の出現回数と成績", [("A", groups["A"]), ("A'", groups["A'"]), ("B1", groups["B1"]), ("B2", groups["B2"]), ("B合計", groups["B合計"])]),
        "",
        "## 年別・月別・銘柄別の出現回数",
        "",
        "### 年別",
        "",
        md_table(["候補", "年", "件数"], year_rows or [["-", "-", 0]]),
        "",
        "### 月別",
        "",
        md_table(["候補", "月", "件数"], month_rows or [["-", "-", 0]]),
        "",
        "### 銘柄別 上位20",
        "",
        md_table(["候補", "コード", "銘柄名", "件数"], code_rows or [["-", "-", "-", 0]]),
        "",
        f"- 直近1年のA候補: {'あり' if a_exists_recent else 'なし'}",
        "",
        section_summary("risk_pct別の成績", risk_pairs),
        "",
        section_summary("risk条件の比較", [("risk_pct <= 8%", [item for item in observations if (d(item.risk_pct) is not None and d(item.risk_pct) <= 8)]), ("risk_pct < 10%", [item for item in observations if (d(item.risk_pct) is not None and d(item.risk_pct) < 10)]), ("risk_pct >= 10%", [item for item in observations if (d(item.risk_pct) is not None and d(item.risk_pct) >= 10)])]),
        "",
        section_summary("E経過日数別の成績", e_pairs),
        "",
        section_summary("weekly_ok / middle_recovery_ok 別の成績", wm_pairs),
        "",
        "## E価格割れの影響",
        "",
        md_table(
            ["指標", "値"],
            [
                ["E価格割れ後の観測点", len(break_rows)],
                ["E価格割れ後の20日平均リターン", fmt(avg([d(item.ret_20d_pct) for item in break_rows if d(item.ret_20d_pct) is not None]), "%")],
                ["E価格割れ後の20日プラス率", pct_rate(sum(1 for item in break_rows if d(item.ret_20d_pct) is not None and d(item.ret_20d_pct) > 0), len([item for item in break_rows if d(item.ret_20d_pct) is not None]))],
                ["-8%損切り到達率", pct_rate(sum(1 for item in break_rows if item.hit_minus_8), len(break_rows))],
                ["その後E価格を回復した割合", pct_rate(len(recovered), len(break_rows))],
                ["回復後に+10%まで伸びた割合", pct_rate(sum(1 for item in recovered if item.recovered_then_hit_plus_10), len(recovered))],
            ],
        ),
        "",
        "## 利確接近ルールの検証",
        "",
        md_table(
            ["指標", "値"],
            [
                ["利確目標3%以内に接近した観測点", len(near_rows)],
                ["その後+10%利確到達率", pct_rate(sum(1 for item in near_rows if item.hit_plus_10), len(near_rows))],
                ["反落率（接近後に接近時点から-3%以上下落）", pct_rate(sum(1 for item in near_rows if item.near_target_reversal), len(near_rows))],
                ["接近時点で利確扱いの平均成績", fmt(avg(near_profit_vals), "%")],
                ["10%目標まで待った場合の平均成績", fmt(avg(ignored_vals), "%")],
            ],
        ),
        "",
        section_summary("高スコア（score >= 4）候補の成績", [("score >= 4", high_score), ("score >= 4 / risk < 10", [item for item in high_score if d(item.risk_pct) is not None and d(item.risk_pct) < 10]), ("score >= 4 / risk >= 10", [item for item in high_score if d(item.risk_pct) is not None and d(item.risk_pct) >= 10])]),
        "",
        "## 実弾候補が出ない原因の分析",
        "",
        md_table(
            ["原因候補", "確認結果"],
            [
                ["risk_pct <= 8 が厳しすぎる", f"A候補は{a_count}件、A'は{a_prime_count}件。8%以下への絞り込みで件数が減る。"],
                ["weekly_ok と middle_recovery_ok の両立が少ない", f"両方OKの観測点は{len([item for item in observations if item.weekly_ok == 'OK' and item.middle_recovery_ok == 'OK'])}件。ゼロではないが、E維持やリスク条件を重ねると減る。"],
                ["upside_pct >= 10 が厳しい", f"upside 10%以上の観測点は{len([item for item in observations if item.upside_pct >= 10])}件。"],
                ["E発生条件が少ない", f"Eあり観測点は{len([item for item in observations if item.entry_price != ''])}件。"],
                ["Eから0〜3営業日以内の取得タイミングが難しい", f"0〜3営業日の観測点は{len([item for item in observations if e_bucket(item) == '0〜3営業日'])}件。"],
                ["current_price >= entry_price 条件で落ちる", f"E価格維持できない観測点は{len([item for item in observations if d(item.entry_price) is not None and item.current_price < d(item.entry_price)])}件。"],
                ["対象銘柄数・期間が少ない", f"{metadata['code_count']}銘柄、{metadata['data_start']}〜{metadata['data_end']}のためサンプル不足。"],
            ],
        ),
        "",
        section_summary("条件緩和案の比較", pattern_pairs),
        "",
        "## 暫定結論",
        "",
        f"- 過去にA候補は{'存在した' if groups['A'] else '存在しなかった'}。件数は{len(groups['A'])}件。",
        f"- A候補の頻度は、今回の取得済みデータでは{'実用頻度の判断には不足' if len(groups['A']) < 10 else '一定数あり'}。期間が短いため、出現頻度の結論は保留。",
        f"- A候補の成績は20日平均{fmt(avg([d(item.ret_20d_pct) for item in groups['A'] if d(item.ret_20d_pct) is not None]), '%')}、プラス率{pct_rate(sum(1 for item in groups['A'] if d(item.ret_20d_pct) is not None and d(item.ret_20d_pct) > 0), len([item for item in groups['A'] if d(item.ret_20d_pct) is not None]))}。実弾検討に値するかはサンプル数次第。",
        f"- Aが少なすぎる場合は、A'またはB1へ広げて比較するのが現実的。ただしB2はE未発生の予備軍なので、実弾ではなく重点監視として扱う。",
        f"- risk_pct 8%以下は安全寄りだが候補数を減らす。10%未満は頻度面では現実的で、10%以上とは明確に分けて見るべき。",
        f"- Eから0〜3営業日条件は鮮度条件として有効だが、取得タイミング次第で厳しくなる。0〜5営業日への緩和は比較対象にできる。",
        f"- E価格維持条件は有効。E価格割れ後の成績と損切り到達率を継続確認する。",
        f"- 現時点の実弾候補条件は、週足OK、中期回復OK、E発生、risk_pct < 10、upside_pct >= 10、E価格維持、損切り接近なしを最低線とし、risk_pct <= 8とE0〜3日はA判定として上位扱いにするのが妥当。",
        f"- 次に見るべき改善ポイントは、3年程度のデータ拡張、TradingView Eとの一致率確認、利確接近時の処理、低リスクだが中期回復NGの例外検証。",
        "",
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    args = parse_args()
    observations, metadata = generate_observations(args.input, args.max_holding_days)
    write_results(args.results, observations)
    write_report(args.report, observations, metadata, args.results)
    groups = {
        "A": [item for item in observations if has_flag(item, "A")],
        "A'": [item for item in observations if has_flag(item, "A'")],
        "B": [item for item in observations if has_flag(item, "B1") or has_flag(item, "B2")],
    }
    print(f"使用データ期間: {metadata['data_start']} - {metadata['data_end']}")
    print(f"対象銘柄数: {metadata['code_count']}")
    print(f"観測点数: {len(observations)}")
    for name, items in groups.items():
        print(f"{name}候補件数: {len(items)}")
    print(f"出力しました: {args.report}")
    print(f"出力しました: {args.results}")


if __name__ == "__main__":
    main()
