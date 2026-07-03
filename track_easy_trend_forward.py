#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd


PROJECT_DIR = Path(__file__).resolve().parent
OUT_DIR = PROJECT_DIR / "output"
DAILY_CSV = PROJECT_DIR / "data/processed/top2000_daily/top2000_daily.csv"
TRACKING_DIR = PROJECT_DIR / "data/forward_tracking"
FORWARD_LOG = TRACKING_DIR / "forward_log.csv"
SUMMARY_DIR = OUT_DIR
JST = ZoneInfo("Asia/Tokyo")

FORWARD_COLUMNS = [
    "entry_date",
    "code",
    "name",
    "bucket",
    "entry_price",
    "stop_price",
    "target_price",
    "exit_rule",
    "agg_grade",
    "exp_grade",
    "pf",
    "p10",
    "status",
    "exit_date",
    "exit_price",
    "exit_reason",
    "return_pct",
]


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Easy Trend通知候補の前向き仮想実績を記録・更新します。")
    p.add_argument("--date", help="処理対象日(JST, YYYY-MM-DD)。省略時は最新daily_slack_reportを使用。")
    p.add_argument("--report-json", type=Path, help="daily_slack_report_YYYY-MM-DD.jsonを明示指定。")
    p.add_argument("--daily-csv", type=Path, default=DAILY_CSV)
    p.add_argument("--forward-log", type=Path, default=FORWARD_LOG)
    return p.parse_args()


def safe_float(value: object, default: float = 0.0) -> float:
    try:
        if value is None or pd.isna(value):
            return default
        return float(value)
    except Exception:
        return default


def report_path_for(day: str | None) -> Path:
    if day:
        return OUT_DIR / f"daily_slack_report_{day}.json"
    reports = sorted(OUT_DIR.glob("daily_slack_report_*.json"))
    if not reports:
        raise FileNotFoundError("daily_slack_report_*.json が見つかりません")
    return reports[-1]


def load_forward_log(path: Path = FORWARD_LOG) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame(columns=FORWARD_COLUMNS)
    df = pd.read_csv(path, dtype={"code": str})
    for col in FORWARD_COLUMNS:
        if col not in df.columns:
            df[col] = ""
    return df[FORWARD_COLUMNS]


def write_forward_log(df: pd.DataFrame, path: Path = FORWARD_LOG) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    df = df.copy()
    for col in FORWARD_COLUMNS:
        if col not in df.columns:
            df[col] = ""
    df[FORWARD_COLUMNS].to_csv(path, index=False, encoding="utf-8-sig")


def entry_from_candidate(entry_date: str, row: dict[str, object]) -> dict[str, object]:
    monster = str(row.get("aggressive_action")) == "monster_buy_candidate"
    plan = row.get("lot_plan", {}) or {}
    close = safe_float(row.get("close"))
    stop = safe_float(str(plan.get("stop_line", "")).replace(",", ""), close * (0.80 if monster else 0.85))
    target = safe_float(str(plan.get("take_profit_line", "")).replace(",", ""), close * (1.30 if monster else 1.25))
    return {
        "entry_date": entry_date,
        "code": str(row.get("code")),
        "name": row.get("name", ""),
        "bucket": "monster" if monster else "buy",
        "entry_price": close,
        "stop_price": stop,
        "target_price": target,
        "exit_rule": "trend_risk_20" if monster else "trend_risk_15",
        "agg_grade": row.get("aggressive_grade", ""),
        "exp_grade": row.get("expectancy_grade", ""),
        "pf": safe_float(row.get("pf_20d")),
        "p10": safe_float(row.get("plus10_rate")),
        "status": "open",
        "exit_date": "",
        "exit_price": "",
        "exit_reason": "",
        "return_pct": "",
    }


def append_new_entries(log: pd.DataFrame, payload: dict[str, object]) -> pd.DataFrame:
    entry_date = str(payload.get("date"))
    candidates = payload.get("buy_candidates", []) or []
    if not candidates:
        return log
    open_codes = set(log.loc[log["status"].eq("open"), "code"].astype(str)) if not log.empty else set()
    rows = []
    for row in candidates:
        code = str(row.get("code"))
        if code in open_codes:
            continue
        rows.append(entry_from_candidate(entry_date, row))
        open_codes.add(code)
    if not rows:
        return log
    new_rows = pd.DataFrame(rows, columns=FORWARD_COLUMNS)
    if log.empty:
        return new_rows
    return pd.concat([log, new_rows], ignore_index=True)


def close_price_for_bar(bar: pd.Series, stop: float, target: float) -> tuple[str, float] | None:
    open_price = safe_float(bar.get("open"))
    low = safe_float(bar.get("low"))
    high = safe_float(bar.get("high"))
    if open_price and open_price <= stop:
        return "stop", open_price
    if low <= stop:
        return "stop", stop
    if open_price and open_price >= target:
        return "target", open_price
    if high >= target:
        return "target", target
    return None


def truthy(value: object) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y"}
    return bool(value)


def update_open_positions(log: pd.DataFrame, daily: pd.DataFrame, as_of: str) -> pd.DataFrame:
    if log.empty:
        return log
    out = log.copy()
    for col in ["exit_date", "exit_reason", "status"]:
        if col in out.columns:
            out[col] = out[col].astype(object)
    daily = daily.copy()
    daily["date"] = pd.to_datetime(daily["date"], errors="coerce").dt.date.astype(str)
    as_of_date = date.fromisoformat(as_of)
    for idx, pos in out[out["status"].eq("open")].iterrows():
        code = str(pos["code"])
        entry_date = str(pos["entry_date"])
        bars = daily[(daily["code"].astype(str).eq(code)) & (daily["date"] > entry_date) & (daily["date"] <= as_of)].sort_values("date")
        if bars.empty:
            continue
        entry_price = safe_float(pos["entry_price"])
        stop = safe_float(pos["stop_price"])
        target = safe_float(pos["target_price"])
        max_hold = 80 if str(pos["bucket"]) == "monster" else 60
        for hold_days, (_, bar) in enumerate(bars.iterrows(), start=1):
            if truthy(bar.get("split_taint", False)):
                reason = "data_anomaly"
                exit_price = safe_float(bar.get("close"))
            else:
                hit = close_price_for_bar(bar, stop, target)
                if hit:
                    reason, exit_price = hit
                elif hold_days >= max_hold:
                    reason = "time"
                    exit_price = safe_float(bar.get("close"))
                else:
                    continue
            out.loc[idx, "status"] = "closed"
            out.loc[idx, "exit_date"] = str(bar["date"])
            out.loc[idx, "exit_price"] = exit_price
            out.loc[idx, "exit_reason"] = reason
            out.loc[idx, "return_pct"] = (exit_price / entry_price - 1) * 100 if entry_price else 0.0
            break
    return out


def profit_factor(returns: pd.Series) -> float | None:
    wins = returns[returns > 0].sum()
    losses = -returns[returns < 0].sum()
    if losses == 0:
        return None if wins == 0 else float("inf")
    return float(wins / losses)


def max_losing_streak(returns: pd.Series) -> int:
    streak = best = 0
    for value in returns:
        if value < 0:
            streak += 1
            best = max(best, streak)
        else:
            streak = 0
    return best


def tracking_summary(log: pd.DataFrame) -> dict[str, object]:
    closed = log[(log["status"].eq("closed")) & (~log["exit_reason"].eq("data_anomaly"))].copy()
    closed["return_pct"] = pd.to_numeric(closed["return_pct"], errors="coerce")
    closed = closed.dropna(subset=["return_pct"]).sort_values(["exit_date", "entry_date", "code"])
    returns = closed["return_pct"]
    recent = returns.tail(20)
    by_bucket = {}
    for bucket, g in closed.groupby("bucket"):
        r = g["return_pct"]
        by_bucket[bucket] = {
            "closed": int(len(g)),
            "win_rate": float((r > 0).mean() * 100) if len(r) else 0.0,
            "pf": profit_factor(r),
            "avg_return": float(r.mean()) if len(r) else 0.0,
        }
    return {
        "closed": int(len(closed)),
        "win_rate": float((returns > 0).mean() * 100) if len(returns) else 0.0,
        "pf": profit_factor(returns),
        "avg_return": float(returns.mean()) if len(returns) else 0.0,
        "recent20_pf": profit_factor(recent),
        "max_losing_streak": max_losing_streak(returns),
        "by_bucket": by_bucket,
        "excluded_data_anomaly": int(((log["status"].eq("closed")) & (log["exit_reason"].eq("data_anomaly"))).sum()) if not log.empty else 0,
    }


def fmt_pf(value: object) -> str:
    if value == float("inf"):
        return "∞"
    if value is None or pd.isna(value):
        return "-"
    return f"{float(value):.2f}"


def slack_forward_line(summary: dict[str, object]) -> str:
    closed = int(summary.get("closed", 0) or 0)
    if closed < 10:
        return f"📈 フォワード実績: 蓄積中(クローズ{closed}件)"
    return f"📈 フォワード実績: {closed}件クローズ | PF {fmt_pf(summary.get('pf'))} | 勝率 {float(summary.get('win_rate', 0.0)):.0f}%"


def write_summary(summary: dict[str, object], day: str) -> Path:
    SUMMARY_DIR.mkdir(parents=True, exist_ok=True)
    path = SUMMARY_DIR / f"forward_tracking_summary_{day}.md"
    bucket_lines = []
    for bucket, values in (summary.get("by_bucket", {}) or {}).items():
        bucket_lines.append(
            f"| {bucket} | {values['closed']} | {values['win_rate']:.1f}% | {fmt_pf(values['pf'])} | {values['avg_return']:.2f}% |"
        )
    if not bucket_lines:
        bucket_lines.append("| - | 0 | - | - | - |")
    path.write_text(
        "\n".join(
            [
                f"# Easy Trend フォワード実績 {day}",
                "",
                "通知終値ベースの仮想トラッキングです。実際の約定・寄り付き価格・スリッページとは異なります。",
                "",
                f"- クローズ済み件数: {summary['closed']}",
                f"- 勝率: {summary['win_rate']:.1f}%",
                f"- PF: {fmt_pf(summary['pf'])}",
                f"- 平均リターン: {summary['avg_return']:.2f}%",
                f"- 直近20件PF: {fmt_pf(summary['recent20_pf'])}",
                f"- 最大連敗: {summary['max_losing_streak']}",
                f"- data_anomaly除外: {summary['excluded_data_anomaly']}",
                "",
                "| bucket | closed | win_rate | PF | avg_return |",
                "| --- | ---: | ---: | ---: | ---: |",
                *bucket_lines,
                "",
            ]
        ),
        encoding="utf-8",
    )
    return path


def run(report_json: Path, daily_csv: Path, forward_log: Path) -> dict[str, object]:
    payload = json.loads(report_json.read_text(encoding="utf-8"))
    day = str(payload.get("date"))
    log = load_forward_log(forward_log)
    log = append_new_entries(log, payload)
    daily = pd.read_csv(daily_csv, dtype={"code": str}, low_memory=False)
    log = update_open_positions(log, daily, day)
    write_forward_log(log, forward_log)
    summary = tracking_summary(log)
    write_summary(summary, day)
    return summary


def main() -> int:
    args = parse_args()
    report_json = args.report_json or report_path_for(args.date)
    summary = run(report_json, args.daily_csv, args.forward_log)
    print(slack_forward_line(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
