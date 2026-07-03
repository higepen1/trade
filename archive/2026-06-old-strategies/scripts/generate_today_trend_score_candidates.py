#!/usr/bin/env python3
from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

from validate_trend_score_top500 import DEFAULT_DAILY, danger_flags, load_daily, md_table, score_row


OUT_DIR = Path("output")
COLUMNS = [
    "code",
    "name",
    "close",
    "trend_score",
    "trend_score_rank",
    "break20",
    "break60",
    "break_ytd",
    "break_pullback",
    "volume_ratio",
    "value_ratio",
    "rel20_pct",
    "rel60_pct",
    "ret5_pct",
    "ret10_pct",
    "ret20_pct",
    "danger_flags",
    "danger_flags_count",
    "hundred_loss_8pct",
    "shares_for_10k_loss",
    "action",
    "reason",
]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="最新日のtop500日足にトレンドスコアを付与します。")
    parser.add_argument("--daily", type=Path, default=DEFAULT_DAILY)
    parser.add_argument("--start", default="2021-04-07")
    return parser.parse_args()


def fnum(value: object, digits: int = 2) -> str:
    if value is None or value == "" or pd.isna(value):
        return "-"
    return f"{float(value):,.{digits}f}".rstrip("0").rstrip(".")


def fpct(value: object) -> str:
    if value is None or value == "" or pd.isna(value):
        return "-"
    return f"{float(value):.2f}%"


def fmt_bool(value: object) -> str:
    return "true" if bool(value) else "false"


def latest_rows(daily_by_code: dict[str, pd.DataFrame]) -> tuple[pd.Timestamp, pd.DataFrame]:
    latest_date = max(pd.Timestamp(g["date"].max()).normalize() for g in daily_by_code.values() if not g.empty)
    rows: list[dict[str, object]] = []
    for code, g in daily_by_code.items():
        today = g[g["date"].dt.normalize().eq(latest_date)]
        if today.empty:
            continue
        row = today.iloc[-1]
        score = score_row(row)
        flags = danger_flags(row)
        liquid_ok = not bool(row["danger_low_value"])
        action, reason = classify_action(row, int(score["trend_score"]), len(flags), liquid_ok)
        rows.append(
            {
                "code": str(code),
                "name": row["name"],
                "close": round(float(row["close"]), 4),
                **score,
                "break20": bool(row["break20"]),
                "break60": bool(row["break60"]),
                "break_ytd": bool(row["break_ytd"]),
                "break_pullback": bool(row["break_pullback"]),
                "volume_ratio": round(float(row["volume_ratio"]), 4) if pd.notna(row["volume_ratio"]) else "",
                "value_ratio": round(float(row["value_ratio"]), 4) if pd.notna(row["value_ratio"]) else "",
                "rel20_pct": round(float(row["rel20_pct"]), 4) if pd.notna(row["rel20_pct"]) else "",
                "rel60_pct": round(float(row["rel60_pct"]), 4) if pd.notna(row["rel60_pct"]) else "",
                "ret5_pct": round(float(row["ret5_pct"]), 4) if pd.notna(row["ret5_pct"]) else "",
                "ret10_pct": round(float(row["ret10_pct"]), 4) if pd.notna(row["ret10_pct"]) else "",
                "ret20_pct": round(float(row["ret20_pct"]), 4) if pd.notna(row["ret20_pct"]) else "",
                "danger_flags": ";".join(flags),
                "danger_flags_count": len(flags),
                "hundred_loss_8pct": round(float(row["hundred_loss_8pct"]), 2),
                "shares_for_10k_loss": int(row["shares_for_10k_loss"]),
                "action": action,
                "reason": reason,
                "liquid_ok": liquid_ok,
                "value_avg20": float(row["value_avg20"]) if pd.notna(row["value_avg20"]) else 0.0,
            }
        )
    out = pd.DataFrame(rows)
    out = out.sort_values(["trend_score", "value_ratio", "rel20_pct", "volume_ratio"], ascending=[False, False, False, False]).reset_index(drop=True)
    out["trend_score_rank"] = range(1, len(out) + 1)
    return latest_date, out


def classify_action(row: pd.Series, score: int, danger_count: int, liquid_ok: bool) -> tuple[str, str]:
    avoid_reasons = []
    if danger_count >= 2:
        avoid_reasons.append("警戒フラグ2個以上")
    if float(row["hundred_loss_8pct"]) > 20_000:
        avoid_reasons.append("100株-8%損失2万円超")
    if not liquid_ok:
        avoid_reasons.append("売買代金不足")
    if avoid_reasons:
        return "avoid", "、".join(avoid_reasons)

    if score >= 85 and danger_count <= 1 and liquid_ok:
        return "buy_candidate", "score>=85、警戒フラグ1個以下、流動性OK"

    high_break = bool(row["break20"]) or bool(row["break60"]) or bool(row["break_ytd"])
    overheated = bool(row["danger_today_plus10"]) or bool(row["danger_5d_plus25"]) or float(row.get("ret5_pct", 0) or 0) >= 15
    if high_break and overheated and not bool(row["break_pullback"]):
        return "wait_pullback", "高値更新後で過熱、初押し未発生"

    if score >= 80 or bool(row["break_pullback"]):
        return "monitor", "score>=80 または break_pullback=true"

    return "", "表示条件未達"


def section_df(df: pd.DataFrame, section: str) -> pd.DataFrame:
    if section == "buy":
        return df[(df["trend_score"] >= 85) & (df["danger_flags_count"] <= 1) & df["liquid_ok"]].copy()
    if section == "monitor":
        return df[df["trend_score"] >= 80].copy()
    if section == "pullback":
        return df[df["break_pullback"]].copy()
    if section == "danger":
        return df[df["danger_flags_count"] >= 2].copy()
    raise ValueError(section)


def table_for(df: pd.DataFrame) -> str:
    headers = [
        "code",
        "name",
        "close",
        "score",
        "rank",
        "b20",
        "b60",
        "ytd",
        "pullback",
        "vol",
        "value",
        "rel20",
        "rel60",
        "ret5",
        "ret10",
        "ret20",
        "danger",
        "d_count",
        "100株-8%",
        "10k株数",
        "action",
        "reason",
    ]
    rows = []
    for r in df.itertuples(index=False):
        rows.append(
            [
                r.code,
                r.name,
                fnum(r.close),
                r.trend_score,
                r.trend_score_rank,
                fmt_bool(r.break20),
                fmt_bool(r.break60),
                fmt_bool(r.break_ytd),
                fmt_bool(r.break_pullback),
                fnum(r.volume_ratio),
                fnum(r.value_ratio),
                fpct(r.rel20_pct),
                fpct(r.rel60_pct),
                fpct(r.ret5_pct),
                fpct(r.ret10_pct),
                fpct(r.ret20_pct),
                r.danger_flags or "-",
                r.danger_flags_count,
                fnum(r.hundred_loss_8pct),
                r.shares_for_10k_loss,
                r.action,
                r.reason,
            ]
        )
    return md_table(headers, rows)


def write_outputs(latest_date: pd.Timestamp, df: pd.DataFrame) -> tuple[Path, Path]:
    date_s = latest_date.date().isoformat()
    csv_path = OUT_DIR / f"today_trend_score_candidates_{date_s}.csv"
    md_path = OUT_DIR / f"today_trend_score_candidates_{date_s}.md"
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    output_df = df[COLUMNS].copy()
    output_df.to_csv(csv_path, index=False, encoding="utf-8-sig")

    buy = section_df(df, "buy")
    monitor = section_df(df, "monitor")
    pullback = section_df(df, "pullback")
    danger = section_df(df, "danger")
    md_path.write_text(
        "\n".join(
            [
                f"# 今日のトレンドスコア候補 {date_s}",
                "",
                f"- 対象行数: {len(df)}",
                f"- 実弾候補: {len(buy)}",
                f"- 監視候補(score>=80): {len(monitor)}",
                f"- 初押し候補: {len(pullback)}",
                f"- 高値掴み警戒候補: {len(danger)}",
                "",
                "## 1. score>=85 かつ danger_flags_count<=1 の実弾候補",
                table_for(buy),
                "",
                "## 2. score>=80 の監視候補",
                table_for(monitor),
                "",
                "## 3. break_pullback=true の初押し候補",
                table_for(pullback),
                "",
                "## 4. danger_flags_count>=2 の高値掴み警戒候補",
                table_for(danger),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    return md_path, csv_path


def main() -> None:
    args = parse_args()
    daily = load_daily(args.daily, args.start)
    latest_date, df = latest_rows(daily)
    md_path, csv_path = write_outputs(latest_date, df)
    print(f"latest_date: {latest_date.date().isoformat()}")
    print(f"rows: {len(df)}")
    print(f"markdown: {md_path}")
    print(f"csv: {csv_path}")


if __name__ == "__main__":
    main()
