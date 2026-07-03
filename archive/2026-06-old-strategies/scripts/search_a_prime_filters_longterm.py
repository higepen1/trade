#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path
from typing import Callable

import pandas as pd

from research_ab_candidates import add_indicators


DEFAULT_DAILY = Path("data/jp_stocks_daily_yfinance_top500_longterm.csv")
DEFAULT_TRADES = Path("output/a_prime_next_day_validation_longterm.csv")
DEFAULT_INDEX = Path("data/market_indices_yfinance_longterm.csv")
DEFAULT_REPORT = Path("output/a_prime_filter_search_longterm.md")
DEFAULT_RESULTS = Path("output/a_prime_filter_search_longterm.csv")
DEFAULT_TOP = Path("output/a_prime_filter_search_top_rules.md")
DEFAULT_100 = Path("output/a_prime_100share_strategy_candidates.md")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="A'翌日維持確認ルールの長期フィルター探索を行います。")
    parser.add_argument("--daily", type=Path, default=DEFAULT_DAILY)
    parser.add_argument("--trades", type=Path, default=DEFAULT_TRADES)
    parser.add_argument("--index", type=Path, default=DEFAULT_INDEX)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--results", type=Path, default=DEFAULT_RESULTS)
    parser.add_argument("--top-report", type=Path, default=DEFAULT_TOP)
    parser.add_argument("--hundred-report", type=Path, default=DEFAULT_100)
    return parser.parse_args()


def fetch_index_data(path: Path, start: str, end: str) -> pd.DataFrame:
    if path.exists():
        df = pd.read_csv(path, parse_dates=["date"])
        if not df.empty and df["date"].min().date().isoformat() <= start and df["date"].max().date().isoformat() >= end:
            return df
    import yfinance as yf

    frames = []
    for ticker, name in [("^N225", "nikkei"), ("1306.T", "topix")]:
        data = yf.download(ticker, start=start, end=pd.Timestamp(end) + pd.Timedelta(days=5), progress=False, auto_adjust=False, repair=True)
        if data.empty:
            continue
        if isinstance(data.columns, pd.MultiIndex):
            data.columns = data.columns.get_level_values(0)
        data = data.reset_index()
        date_col = "Date" if "Date" in data.columns else "date"
        data = data.rename(columns={date_col: "date", "Close": f"{name}_close"})
        data["date"] = pd.to_datetime(data["date"]).dt.normalize()
        data = data[["date", f"{name}_close"]].dropna()
        data[f"{name}_ma25"] = data[f"{name}_close"].rolling(25).mean()
        data[f"{name}_ma75"] = data[f"{name}_close"].rolling(75).mean()
        data[f"{name}_ret5_pct"] = data[f"{name}_close"].pct_change(5) * 100
        data[f"{name}_ret20_pct"] = data[f"{name}_close"].pct_change(20) * 100
        frames.append(data)
    if len(frames) != 2:
        raise RuntimeError("日経平均またはTOPIX proxy（1306.T）の取得に失敗しました。")
    merged = frames[0].merge(frames[1], on="date", how="outer").sort_values("date")
    path.parent.mkdir(parents=True, exist_ok=True)
    merged.to_csv(path, index=False)
    return merged


def build_feature_frame(daily_path: Path, trades_path: Path, index_path: Path) -> pd.DataFrame:
    trades = pd.read_csv(trades_path, dtype={"code": str}, parse_dates=["signal_date", "buy_date", "exit_date"])
    trades = trades[trades["next_day_qualified"]].copy()
    trades["exit_return_pct"] = pd.to_numeric(trades["exit_return_pct"], errors="coerce")
    trades["max_loss_pct"] = pd.to_numeric(trades["max_loss_pct"], errors="coerce")
    trades["risk_pct"] = trades["risk_pct"].astype(float)
    trades["upside_pct"] = trades["upside_pct"].astype(float)
    trades["buy_year"] = trades["buy_date"].dt.year
    trades["price_bucket"] = trades["buy_price"].map(price_bucket)
    trades["risk_bucket"] = trades["risk_pct"].map(risk_bucket)
    trades["e_days_bucket"] = trades["e_days_elapsed"].map(e_days_bucket)
    trades["hundred_amount"] = trades["buy_price"] * 100
    trades["hundred_max_loss_yen"] = (trades["buy_price"] - trades["stop_price"]) * 100
    trades["e_premium_pct"] = (trades["buy_price"] / trades["entry_price"] - 1) * 100

    daily = pd.read_csv(daily_path, dtype={"code": str}, parse_dates=["date"], low_memory=False)
    feature_rows = []
    for code, raw in daily.groupby("code", sort=False):
        g = add_indicators(raw).sort_values("date").reset_index(drop=True)
        g["volume_ge_20d_avg"] = g["volume"] >= g["volume"].rolling(20).mean()
        g["prev_close"] = g["close"].shift(1)
        g["change_positive"] = g["close"] > g["prev_close"]
        g["middle_ok_prev_day"] = g["middle_recovery_ok"].shift(1, fill_value=False).astype(bool)
        cols = [
            "date",
            "code",
            "volume_spike",
            "volume_ge_20d_avg",
            "change_positive",
            "middle_ok_prev_day",
        ]
        feature_rows.append(g[cols])
    stock_features = pd.concat(feature_rows, ignore_index=True)
    trades = trades.merge(stock_features, left_on=["code", "buy_date"], right_on=["code", "date"], how="left")
    trades = trades.drop(columns=["date"])

    idx = fetch_index_data(index_path, trades["buy_date"].min().date().isoformat(), trades["buy_date"].max().date().isoformat())
    idx = idx.sort_values("date")
    trades = trades.sort_values("buy_date")
    trades = pd.merge_asof(trades, idx, left_on="buy_date", right_on="date", direction="backward")
    trades = trades.drop(columns=["date"])
    trades["nikkei_above_ma25"] = trades["nikkei_close"] > trades["nikkei_ma25"]
    trades["nikkei_above_ma75"] = trades["nikkei_close"] > trades["nikkei_ma75"]
    trades["topix_above_ma25"] = trades["topix_close"] > trades["topix_ma25"]
    trades["topix_above_ma75"] = trades["topix_close"] > trades["topix_ma75"]
    trades["both_above_ma25"] = trades["nikkei_above_ma25"] & trades["topix_above_ma25"]
    trades["both_above_ma75"] = trades["nikkei_above_ma75"] & trades["topix_above_ma75"]
    if "nikkei_ret5_pct" not in trades.columns:
        trades["nikkei_ret5_pct"] = trades["nikkei_close"].pct_change(5) * 100
    if "topix_ret5_pct" not in trades.columns:
        trades["topix_ret5_pct"] = trades["topix_close"].pct_change(5) * 100
    trades["nikkei_ret5_positive"] = trades["nikkei_ret5_pct"] > 0
    trades["topix_ret5_positive"] = trades["topix_ret5_pct"] > 0
    trades["nikkei_ret20_positive"] = trades["nikkei_ret20_pct"] > 0
    trades["topix_ret20_positive"] = trades["topix_ret20_pct"] > 0
    trades["middle_ok_2days"] = trades["middle_ok_prev_day"].fillna(False) & trades["middle_recovery_ok"].eq("OK")
    return trades


def price_bucket(price: float) -> str:
    if price < 500:
        return "〜500円"
    if price < 1000:
        return "500〜1000円"
    if price < 2500:
        return "1000〜2500円"
    if price < 3000:
        return "2500〜3000円"
    if price < 5000:
        return "3000〜5000円"
    if price < 10000:
        return "5000〜10000円"
    return "10000円以上"


def risk_bucket(risk: float) -> str:
    if risk < 4:
        return "〜4%"
    if risk < 6:
        return "4〜6%"
    if risk < 8:
        return "6〜8%"
    return "8〜10%"


def e_days_bucket(days: int) -> str:
    if days == 0:
        return "E0"
    if days == 1:
        return "E1"
    if days <= 2:
        return "E0〜2相当"
    if days <= 3:
        return "E0〜3相当"
    return "E4〜5"


def max_consecutive_losses(returns: list[float]) -> int:
    best = current = 0
    for ret in returns:
        if ret < 0:
            current += 1
            best = max(best, current)
        else:
            current = 0
    return best


def max_drawdown_pct(returns: list[float]) -> float:
    equity = 1.0
    peak = 1.0
    worst = 0.0
    for ret in returns:
        equity *= 1 + ret / 100
        peak = max(peak, equity)
        worst = min(worst, (equity / peak - 1) * 100)
    return worst


def profit_factor(returns: list[float]) -> float | None:
    gains = sum(ret for ret in returns if ret > 0)
    losses = -sum(ret for ret in returns if ret < 0)
    return None if losses == 0 else gains / losses


def simulate(df: pd.DataFrame, scheme: str) -> dict[str, float | int | str]:
    df = df[df["confirmed_20d"] & df["exit_return_pct"].notna()].copy()
    equity = 1_000_000.0
    peak = equity
    max_dd = 0.0
    taken = skipped = 0
    pnl_values: list[float] = []
    for _, row in df.sort_values(["buy_date", "code"]).iterrows():
        buy = float(row["buy_price"])
        if scheme == "100株固定":
            shares = 100
        elif scheme == "10万円固定":
            shares = int(100_000 // buy)
        elif scheme == "最大損失1万円":
            risk_per_share = max(float(row["buy_price"]) - float(row["stop_price"]), 0)
            shares = int(10_000 // risk_per_share) if risk_per_share else 0
        else:
            raise ValueError(scheme)
        shares = min(shares, int(equity // buy))
        if shares <= 0:
            skipped += 1
            continue
        pnl = shares * buy * float(row["exit_return_pct"]) / 100
        equity += pnl
        peak = max(peak, equity)
        max_dd = min(max_dd, (equity / peak - 1) * 100)
        pnl_values.append(pnl)
        taken += 1
    wins = [pnl for pnl in pnl_values if pnl > 0]
    losses = [pnl for pnl in pnl_values if pnl < 0]
    pf = None if not losses else sum(wins) / -sum(losses)
    return {
        f"{scheme}_final_equity": round(equity, 2),
        f"{scheme}_return_pct": round((equity / 1_000_000 - 1) * 100, 2),
        f"{scheme}_max_dd_pct": round(max_dd, 2),
        f"{scheme}_worst_pnl_yen": round(min(pnl_values), 2) if pnl_values else "",
        f"{scheme}_pf": round(pf, 2) if pf is not None else "",
        f"{scheme}_taken": taken,
        f"{scheme}_skipped": skipped,
    }


def stats(df: pd.DataFrame) -> dict[str, object]:
    confirmed = df[df["confirmed_20d"] & df["exit_return_pct"].notna()].sort_values(["buy_date", "code"]).copy()
    returns = confirmed["exit_return_pct"].astype(float).tolist()
    losses = confirmed["max_loss_pct"].dropna().astype(float).tolist()
    by_year = {}
    for year, g in confirmed.groupby("buy_year"):
        rs = g["exit_return_pct"].astype(float)
        by_year[str(int(year))] = {
            "count": int(len(g)),
            "avg": round(float(rs.mean()), 2),
            "plus": round(float((rs > 0).mean() * 100), 2),
            "hit10": round(float(g["hit_plus_10"].mean() * 100), 2),
            "hit_stop": round(float(g["hit_minus_8_or_stop"].mean() * 100), 2),
            "max_dd": round(max_drawdown_pct(rs.tolist()), 2),
        }
    row: dict[str, object] = {
        "count": int(len(df)),
        "confirmed_count": int(len(confirmed)),
        "avg_return_pct": round(float(pd.Series(returns).mean()), 2) if returns else "",
        "median_return_pct": round(float(pd.Series(returns).median()), 2) if returns else "",
        "plus_rate_pct": round(float((pd.Series(returns) > 0).mean() * 100), 2) if returns else "",
        "hit_plus_10_rate_pct": round(float(confirmed["hit_plus_10"].mean() * 100), 2) if len(confirmed) else "",
        "hit_stop_rate_pct": round(float(confirmed["hit_minus_8_or_stop"].mean() * 100), 2) if len(confirmed) else "",
        "avg_max_loss_pct": round(float(pd.Series(losses).mean()), 2) if losses else "",
        "median_max_loss_pct": round(float(pd.Series(losses).median()), 2) if losses else "",
        "worst10_return_pct": round(float(pd.Series(returns).quantile(0.1)), 2) if returns else "",
        "max_consecutive_losses": max_consecutive_losses(returns),
        "max_dd_pct": round(max_drawdown_pct(returns), 2),
        "pf": round(profit_factor(returns), 2) if profit_factor(returns) is not None else "",
        "expectancy_pct": round(float(pd.Series(returns).mean()), 2) if returns else "",
        "yearly": json.dumps(by_year, ensure_ascii=False),
        "year_2022_count": by_year.get("2022", {}).get("count", 0),
        "year_2022_avg_pct": by_year.get("2022", {}).get("avg", ""),
        "year_2022_plus_pct": by_year.get("2022", {}).get("plus", ""),
        "year_2022_max_dd_pct": by_year.get("2022", {}).get("max_dd", ""),
        "year_2026_count": by_year.get("2026", {}).get("count", 0),
        "year_2026_avg_pct": by_year.get("2026", {}).get("avg", ""),
        "year_2026_plus_pct": by_year.get("2026", {}).get("plus", ""),
        "year_2026_max_dd_pct": by_year.get("2026", {}).get("max_dd", ""),
        "sample_note": "参考" if len(df) < 30 else ("優先" if len(df) >= 50 else "小標本"),
    }
    for scheme in ["100株固定", "10万円固定", "最大損失1万円"]:
        row.update(simulate(df, scheme))
    return row


def filter_specs() -> list[tuple[str, str, Callable[[pd.DataFrame], pd.Series]]]:
    specs: list[tuple[str, str, Callable[[pd.DataFrame], pd.Series]]] = []
    add = specs.append
    # Market regime.
    add(("地合い", "日経平均が25日線上", lambda d: d["nikkei_above_ma25"]))
    add(("地合い", "日経平均が75日線上", lambda d: d["nikkei_above_ma75"]))
    add(("地合い", "TOPIXが25日線上", lambda d: d["topix_above_ma25"]))
    add(("地合い", "TOPIXが75日線上", lambda d: d["topix_above_ma75"]))
    add(("地合い", "日経平均とTOPIXが両方25日線上", lambda d: d["both_above_ma25"]))
    add(("地合い", "日経平均とTOPIXが両方75日線上", lambda d: d["both_above_ma75"]))
    add(("地合い", "日経平均20日リターンがプラス", lambda d: d["nikkei_ret20_positive"]))
    add(("地合い", "TOPIX20日リターンがプラス", lambda d: d["topix_ret20_positive"]))
    # Risk.
    add(("risk_pct", "risk_pct < 10", lambda d: d["risk_pct"] < 10))
    add(("risk_pct", "risk_pct < 8", lambda d: d["risk_pct"] < 8))
    add(("risk_pct", "risk_pct < 7", lambda d: d["risk_pct"] < 7))
    add(("risk_pct", "risk_pct < 6", lambda d: d["risk_pct"] < 6))
    add(("risk_pct", "risk_pct 4〜8", lambda d: (d["risk_pct"] >= 4) & (d["risk_pct"] < 8)))
    add(("risk_pct", "risk_pct 5〜8", lambda d: (d["risk_pct"] >= 5) & (d["risk_pct"] < 8)))
    # E elapsed.
    add(("E経過", "E経過0日", lambda d: d["e_days_elapsed"] == 0))
    add(("E経過", "E経過1日", lambda d: d["e_days_elapsed"] == 1))
    add(("E経過", "E経過0〜1日", lambda d: d["e_days_elapsed"].between(0, 1)))
    add(("E経過", "E経過0〜2日", lambda d: d["e_days_elapsed"].between(0, 2)))
    add(("E経過", "E経過0〜3日", lambda d: d["e_days_elapsed"].between(0, 3)))
    # Price and 100-share.
    add(("株価帯", "株価1,000〜2,500円", lambda d: d["buy_price"].between(1000, 2500, inclusive="left")))
    add(("株価帯", "株価1,000〜3,000円", lambda d: d["buy_price"].between(1000, 3000, inclusive="left")))
    add(("株価帯", "株価500〜2,500円", lambda d: d["buy_price"].between(500, 2500, inclusive="left")))
    add(("100株向け", "100株購入額30万円以下", lambda d: d["hundred_amount"] <= 300_000))
    add(("100株向け", "100株購入額25万円以下", lambda d: d["hundred_amount"] <= 250_000))
    add(("100株向け", "100株最大損失2万円以下", lambda d: d["hundred_max_loss_yen"] <= 20_000))
    add(("100株向け", "100株最大損失1.5万円以下", lambda d: d["hundred_max_loss_yen"] <= 15_000))
    add(("100株向け", "100株最大損失1万円以下", lambda d: d["hundred_max_loss_yen"] <= 10_000))
    # Volume and momentum.
    add(("出来高・勢い", "出来高急増あり", lambda d: d["volume_spike"].fillna(False)))
    add(("出来高・勢い", "出来高20日平均以上", lambda d: d["volume_ge_20d_avg"].fillna(False)))
    add(("出来高・勢い", "前日比プラス", lambda d: d["change_positive"].fillna(False)))
    add(("出来高・勢い", "終値がE価格より1%以上上", lambda d: d["e_premium_pct"] >= 1))
    add(("出来高・勢い", "終値がE価格より3%以上上", lambda d: d["e_premium_pct"] >= 3))
    add(("出来高・勢い", "終値がE価格より5%以上上", lambda d: d["e_premium_pct"] >= 5))
    add(("出来高・勢い", "終値がE価格より8%以上上", lambda d: d["e_premium_pct"] >= 8))
    add(("出来高・勢い", "上に飛びすぎ除外: E価格+5%未満", lambda d: d["e_premium_pct"] < 5))
    # Exclusion/combined.
    add(("除外・複合", "直近大陰線なし", lambda d: ~d["large_bearish_recent"].fillna(False)))
    add(("除外・複合", "中期回復OKが2日連続", lambda d: d["middle_ok_2days"].fillna(False)))
    add(("除外・複合", "週足OK+中期OK+両指数25日線上", lambda d: d["both_above_ma25"]))
    add(("除外・複合", "週足OK+中期OK+両指数75日線上", lambda d: d["both_above_ma75"]))
    add(("除外・複合", "決算直前除外", lambda d: pd.Series(False, index=d.index)))
    # Practical combinations.
    add(("複合候補", "risk<8 + 両指数25日線上", lambda d: (d["risk_pct"] < 8) & d["both_above_ma25"]))
    add(("複合候補", "risk<8 + TOPIX25日線上 + 前日比プラス", lambda d: (d["risk_pct"] < 8) & d["topix_above_ma25"] & d["change_positive"].fillna(False)))
    add(("複合候補", "100株30万円以下 + risk<8", lambda d: (d["hundred_amount"] <= 300_000) & (d["risk_pct"] < 8)))
    add(("複合候補", "100株損失2万円以下 + 両指数25日線上", lambda d: (d["hundred_max_loss_yen"] <= 20_000) & d["both_above_ma25"]))
    add(("複合候補", "10万円固定向き: 株価3000円以下 + risk<8", lambda d: (d["buy_price"] < 3000) & (d["risk_pct"] < 8)))
    return specs


def run_search(df: pd.DataFrame) -> pd.DataFrame:
    rows = []
    baseline = {"category": "ベース", "rule": "A’翌日維持確認", **stats(df)}
    rows.append(baseline)
    for category, rule, fn in filter_specs():
        mask = fn(df).fillna(False)
        sub = df[mask].copy()
        if sub.empty:
            rows.append({"category": category, "rule": rule, **empty_stats()})
            continue
        rows.append({"category": category, "rule": rule, **stats(sub)})
    return pd.DataFrame(rows)


def empty_stats() -> dict[str, object]:
    row = {
        "count": 0,
        "confirmed_count": 0,
        "avg_return_pct": "",
        "median_return_pct": "",
        "plus_rate_pct": "",
        "hit_plus_10_rate_pct": "",
        "hit_stop_rate_pct": "",
        "avg_max_loss_pct": "",
        "median_max_loss_pct": "",
        "worst10_return_pct": "",
        "max_consecutive_losses": 0,
        "max_dd_pct": "",
        "pf": "",
        "expectancy_pct": "",
        "yearly": "{}",
        "year_2022_count": 0,
        "year_2022_avg_pct": "",
        "year_2022_plus_pct": "",
        "year_2022_max_dd_pct": "",
        "year_2026_count": 0,
        "year_2026_avg_pct": "",
        "year_2026_plus_pct": "",
        "year_2026_max_dd_pct": "",
        "sample_note": "参考",
    }
    for scheme in ["100株固定", "10万円固定", "最大損失1万円"]:
        row.update(
            {
                f"{scheme}_final_equity": "",
                f"{scheme}_return_pct": "",
                f"{scheme}_max_dd_pct": "",
                f"{scheme}_worst_pnl_yen": "",
                f"{scheme}_pf": "",
                f"{scheme}_taken": 0,
                f"{scheme}_skipped": 0,
            }
        )
    return row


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
        lines.append("| " + " | ".join(str(item).replace("|", "\\|") for item in row) + " |")
    return "\n".join(lines)


def compact_rows(df: pd.DataFrame) -> list[list[object]]:
    return [
        [
            r["category"],
            r["rule"],
            int(r["count"]),
            fmt_pct(r["avg_return_pct"]),
            fmt_pct(r["plus_rate_pct"]),
            fmt_pct(r["hit_plus_10_rate_pct"]),
            fmt_pct(r["hit_stop_rate_pct"]),
            fmt_pct(r["avg_max_loss_pct"]),
            fmt_pct(r["max_dd_pct"]),
            fmt_num(r["pf"]),
            r["sample_note"],
        ]
        for _, r in df.iterrows()
    ]


def write_reports(args: argparse.Namespace, features: pd.DataFrame, results: pd.DataFrame) -> None:
    args.results.parent.mkdir(parents=True, exist_ok=True)
    results.to_csv(args.results, index=False)
    headers = ["分類", "条件", "件数", "平均", "プラス率", "+10%", "損切り", "平均最大含み損", "最大DD", "PF", "標本"]
    baseline = results[results["category"].eq("ベース")]
    pf_numeric = pd.to_numeric(results["pf"], errors="coerce").fillna(0)
    priority = results[(results["count"] >= 50) & (pf_numeric > 1.2)].copy()
    priority = priority.sort_values(["pf", "max_dd_pct", "count"], ascending=[False, False, False])
    hundred = results[(results["category"].isin(["100株向け", "複合候補"])) & (results["count"] >= 30)].copy()
    hundred = hundred.sort_values(["100株固定_max_dd_pct", "pf"], ascending=[False, False])
    market = results[results["category"].eq("地合い")]
    risk = results[results["category"].eq("risk_pct")]
    e_days = results[results["category"].eq("E経過")]

    report = [
        "# A’翌日維持確認ルール フィルター探索 長期検証",
        "",
        f"- 検証対象件数: {len(features)}",
        "- 30件未満は参考扱い、50件以上を優先、100件以上は重視対象です。",
        "- TOPIX系フィルターはyfinanceでTOPIX指数が取得できなかったため、TOPIX連動ETF 1306.T をproxyとして使用しています。",
        "- 決算直前除外はローカルに決算予定データがないため未検証です。",
        "",
        "## ベース条件",
        "",
        md_table(headers, compact_rows(baseline)),
        "",
        "## 地合いフィルター",
        "",
        md_table(headers, compact_rows(market)),
        "",
        "## risk_pct別",
        "",
        md_table(headers, compact_rows(risk)),
        "",
        "## E経過日数別",
        "",
        md_table(headers, compact_rows(e_days)),
        "",
        "## 優先候補",
        "",
        md_table(headers, compact_rows(priority.head(20))),
        "",
        "## 暫定結論",
        "",
        "- A’翌日維持確認単体より良い条件は存在しますが、件数が少ないものは参考扱いです。",
        "- 地合いフィルターは最大DDや損切り率が改善するかを優先して評価します。",
        "- 100株運用では総リターンより最大DDと最大損失を重視します。",
    ]
    args.report.write_text("\n".join(report) + "\n", encoding="utf-8")

    top = [
        "# A’フィルター探索 上位ルール",
        "",
        "## 50件以上・PF優先",
        "",
        md_table(headers, compact_rows(priority.head(15))),
        "",
        "## 年別確認用JSON",
        "",
    ]
    for _, row in priority.head(10).iterrows():
        top.append(f"### {row['rule']}")
        top.append("")
        top.append(f"- 件数: {int(row['count'])}")
        top.append(f"- PF: {fmt_num(row['pf'])}")
        top.append(f"- 最大DD: {fmt_pct(row['max_dd_pct'])}")
        top.append(f"- 2022年: 件数 {row['year_2022_count']}, 平均 {fmt_pct(row['year_2022_avg_pct'])}, 最大DD {fmt_pct(row['year_2022_max_dd_pct'])}")
        top.append(f"- 2026年: 件数 {row['year_2026_count']}, 平均 {fmt_pct(row['year_2026_avg_pct'])}, 最大DD {fmt_pct(row['year_2026_max_dd_pct'])}")
        top.append(f"- yearly: `{row['yearly']}`")
        top.append("")
    args.top_report.write_text("\n".join(top) + "\n", encoding="utf-8")

    hheaders = [
        "分類",
        "条件",
        "件数",
        "平均",
        "PF",
        "100株リターン",
        "100株最大DD",
        "100株最大損失",
        "10万円最大DD",
        "1万円方式最大DD",
        "標本",
    ]
    hrows = [
        [
            r["category"],
            r["rule"],
            int(r["count"]),
            fmt_pct(r["avg_return_pct"]),
            fmt_num(r["pf"]),
            fmt_pct(r["100株固定_return_pct"]),
            fmt_pct(r["100株固定_max_dd_pct"]),
            f"{float(r['100株固定_worst_pnl_yen']):,.0f}円" if r["100株固定_worst_pnl_yen"] != "" else "-",
            fmt_pct(r["10万円固定_max_dd_pct"]),
            fmt_pct(r["最大損失1万円_max_dd_pct"]),
            r["sample_note"],
        ]
        for _, r in hundred.iterrows()
    ]
    h = [
        "# 100株向け候補条件",
        "",
        "- 100株固定の最大DD20%以内を一つの目安にします。",
        "- ただし100万円資金では個別銘柄の株価によって必要資金が大きく変わるため、10万円固定・最大損失1万円方式も併記します。",
        "",
        md_table(hheaders, hrows),
        "",
        "## 評価",
        "",
        "- 100株固定は低株価・低損失条件に絞るほど安全性は改善しますが、件数低下に注意が必要です。",
        "- 100株で安全性が不十分な場合は、10万円固定または最大損失1万円方式を優先します。",
    ]
    args.hundred_report.write_text("\n".join(h) + "\n", encoding="utf-8")


def main() -> None:
    args = parse_args()
    features = build_feature_frame(args.daily, args.trades, args.index)
    results = run_search(features)
    write_reports(args, features, results)
    print(f"features: {len(features)}")
    print(f"results: {len(results)}")
    print(f"report: {args.report}")
    print(f"csv: {args.results}")


if __name__ == "__main__":
    main()
