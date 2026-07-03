#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
from pathlib import Path

import pandas as pd


DEFAULT_TRADES = Path("output/a_prime_next_day_validation_longterm.csv")
DEFAULT_DAILY = Path("data/jp_stocks_daily_yfinance_top500_longterm.csv")
DEFAULT_SIGNAL_MD = Path("output/new_100share_signal_dates.md")
DEFAULT_SIGNAL_CSV = Path("output/new_100share_signal_dates.csv")
DEFAULT_FREQ_MD = Path("output/new_100share_signal_frequency.md")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="新主力100株戦略の発生日一覧と頻度を出力します。")
    parser.add_argument("--trades", type=Path, default=DEFAULT_TRADES)
    parser.add_argument("--daily", type=Path, default=DEFAULT_DAILY)
    parser.add_argument("--signal-report", type=Path, default=DEFAULT_SIGNAL_MD)
    parser.add_argument("--signal-csv", type=Path, default=DEFAULT_SIGNAL_CSV)
    parser.add_argument("--frequency-report", type=Path, default=DEFAULT_FREQ_MD)
    return parser.parse_args()


def md_table(headers: list[str], rows: list[list[object]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "| " + " | ".join(["---"] * len(headers)) + " |"]
    for row in rows:
        lines.append("| " + " | ".join(str(item).replace("|", "\\|") for item in row) + " |")
    return "\n".join(lines)


def fnum(value: object, digits: int = 2) -> str:
    if value == "" or value is None or pd.isna(value):
        return ""
    return f"{float(value):,.{digits}f}".rstrip("0").rstrip(".")


def fpct(value: object) -> str:
    if value == "" or value is None or pd.isna(value):
        return ""
    return f"{float(value):.2f}%"


def load_new_100share_signals(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path, dtype={"code": str}, parse_dates=["signal_date", "buy_date", "exit_date"])
    for col in ["buy_price", "entry_price", "stop_price", "target_price", "risk_pct", "upside_pct"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df["hundred_max_loss_yen"] = (df["buy_price"] - df["stop_price"]) * 100
    df["e_price_maintained"] = df["buy_price"] >= df["entry_price"]
    mask = (
        df["next_day_qualified"].astype(bool)
        & df["buy_price"].between(1000, 2500, inclusive="left")
        & (df["hundred_max_loss_yen"] <= 20_000)
        & (df["risk_pct"] < 10)
        & (df["upside_pct"] >= 10)
        & df["weekly_ok"].eq("OK")
        & df["middle_recovery_ok"].eq("OK")
        & df["e_price_maintained"]
    )
    out = df[mask].copy()
    out["take_profit_price"] = out["buy_price"] * 1.10
    out["stop_8pct_price"] = out["buy_price"] * 0.92
    out["strategy_stop_price"] = out[["stop_price", "stop_8pct_price"]].max(axis=1)
    out["strategy_hundred_max_loss_yen"] = (out["buy_price"] - out["strategy_stop_price"]) * 100
    out = out.sort_values(["buy_date", "code"]).reset_index(drop=True)
    return out


def trading_calendar(path: Path) -> list[pd.Timestamp]:
    dates = pd.read_csv(path, usecols=["date"], parse_dates=["date"])["date"].dt.normalize().drop_duplicates()
    return sorted(pd.Timestamp(d) for d in dates)


def business_day_gap_rows(signals: pd.DataFrame, calendar: list[pd.Timestamp]) -> tuple[list[int], list[dict[str, object]]]:
    unique_dates = sorted(pd.Timestamp(d).normalize() for d in signals["buy_date"].drop_duplicates())
    index = {date: pos for pos, date in enumerate(calendar)}
    gaps: list[int] = []
    long_gaps: list[dict[str, object]] = []
    for prev, cur in zip(unique_dates, unique_dates[1:]):
        if prev in index and cur in index:
            gap = index[cur] - index[prev]
            gaps.append(gap)
        else:
            gap = None
        calendar_gap = (cur - prev).days
        if calendar_gap >= 90:
            long_gaps.append(
                {
                    "from": prev.date().isoformat(),
                    "to": cur.date().isoformat(),
                    "calendar_days": calendar_gap,
                    "business_days": gap if gap is not None else "",
                }
            )
    return gaps, long_gaps


def due_date_for_buy(buy_date: pd.Timestamp, calendar: list[pd.Timestamp], holding_days: int = 5) -> str:
    normalized = pd.Timestamp(buy_date).normalize()
    future = [date for date in calendar if date > normalized]
    if len(future) >= holding_days:
        return future[holding_days - 1].date().isoformat()
    return ""


def write_signal_csv(path: Path, signals: pd.DataFrame, calendar: list[pd.Timestamp]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "signal_date",
        "buy_date",
        "code",
        "name",
        "industry",
        "buy_price",
        "entry_price",
        "strategy_stop_price",
        "take_profit_price",
        "exit_due_date_5d",
        "hundred_max_loss_yen",
        "strategy_hundred_max_loss_yen",
        "risk_pct",
        "upside_pct",
        "score",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for _, row in signals.iterrows():
            writer.writerow(
                {
                    "signal_date": row["signal_date"].date().isoformat(),
                    "buy_date": row["buy_date"].date().isoformat(),
                    "code": row["code"],
                    "name": row["name"],
                    "industry": row["industry"],
                    "buy_price": fnum(row["buy_price"]),
                    "entry_price": fnum(row["entry_price"]),
                    "strategy_stop_price": fnum(row["strategy_stop_price"]),
                    "take_profit_price": fnum(row["take_profit_price"]),
                    "exit_due_date_5d": due_date_for_buy(row["buy_date"], calendar),
                    "hundred_max_loss_yen": fnum(row["hundred_max_loss_yen"]),
                    "strategy_hundred_max_loss_yen": fnum(row["strategy_hundred_max_loss_yen"]),
                    "risk_pct": fpct(row["risk_pct"]),
                    "upside_pct": fpct(row["upside_pct"]),
                    "score": row["score"],
                }
            )


def write_signal_report(path: Path, signals: pd.DataFrame, calendar: list[pd.Timestamp]) -> None:
    first = signals.iloc[0] if not signals.empty else None
    rows = []
    for _, row in signals.iterrows():
        rows.append(
            [
                row["signal_date"].date().isoformat(),
                row["buy_date"].date().isoformat(),
                row["code"],
                row["name"],
                fnum(row["buy_price"]),
                fnum(row["entry_price"]),
                fnum(row["strategy_stop_price"]),
                fnum(row["take_profit_price"]),
                due_date_for_buy(row["buy_date"], calendar),
                fnum(row["strategy_hundred_max_loss_yen"]),
                fpct(row["risk_pct"]),
                fpct(row["upside_pct"]),
            ]
        )
    lines = [
        "# 新主力100株戦略 発生日一覧",
        "",
        "## 最初の発生",
    ]
    if first is not None:
        lines.extend(
            [
                f"- 発生日: {first['signal_date'].date().isoformat()}",
                f"- 買付想定日: {first['buy_date'].date().isoformat()}",
                f"- 銘柄: {first['code']} {first['name']}",
                f"- 買付価格: {fnum(first['buy_price'])}円",
                f"- 100株最大損失: {fnum(first['strategy_hundred_max_loss_yen'])}円",
            ]
        )
    else:
        lines.append("- 該当なし")
    lines.extend(
        [
            "",
            "## 全発生日一覧",
            md_table(
                ["発生日", "買付想定日", "コード", "銘柄名", "買付価格", "E価格", "損切り", "利確", "5営業日退出予定", "100株最大損失", "risk", "upside"],
                rows,
            ),
        ]
    )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def count_table(series: pd.Series) -> list[list[object]]:
    return [[str(k), int(v)] for k, v in series.items()]


def write_frequency_report(path: Path, signals: pd.DataFrame, calendar: list[pd.Timestamp]) -> None:
    signals = signals.copy()
    signals["buy_year"] = signals["buy_date"].dt.year
    signals["buy_month"] = signals["buy_date"].dt.to_period("M").astype(str)
    year_counts = signals.groupby("buy_year").size()
    month_counts = signals.groupby("buy_month").size()
    gaps, long_gaps = business_day_gap_rows(signals, calendar)
    recent = signals[signals["buy_year"].between(2024, 2026)]
    y2026 = signals[signals["buy_year"].eq(2026)]

    avg_gap = sum(gaps) / len(gaps) if gaps else None
    median_gap = pd.Series(gaps).median() if gaps else None
    min_gap = min(gaps) if gaps else None
    max_gap = max(gaps) if gaps else None
    unique_buy_dates = signals["buy_date"].dt.date.astype(str).nunique()
    lines = [
        "# 新主力100株戦略 発生頻度分析",
        "",
        "## サマリー",
        md_table(
            ["項目", "値"],
            [
                ["総件数", len(signals)],
                ["ユニーク買付想定日数", unique_buy_dates],
                ["最初の発生日", signals["signal_date"].min().date().isoformat() if len(signals) else "-"],
                ["最初の買付想定日", signals["buy_date"].min().date().isoformat() if len(signals) else "-"],
                ["直近発生日", signals["signal_date"].max().date().isoformat() if len(signals) else "-"],
                ["直近買付想定日", signals["buy_date"].max().date().isoformat() if len(signals) else "-"],
                ["平均発生間隔（営業日）", fnum(avg_gap) if avg_gap is not None else "-"],
                ["中央値発生間隔（営業日）", fnum(median_gap) if median_gap is not None else "-"],
                ["最短発生間隔（営業日）", min_gap if min_gap is not None else "-"],
                ["最長発生間隔（営業日）", max_gap if max_gap is not None else "-"],
                ["3ヶ月以上発生なし", "あり" if long_gaps else "なし"],
                ["2024〜2026件数", len(recent)],
                ["2024〜2026ユニーク買付日数", recent["buy_date"].dt.date.astype(str).nunique()],
                ["2026件数", len(y2026)],
            ],
        ),
        "",
        "## 年別件数",
        md_table(["年", "件数"], count_table(year_counts)),
        "",
        "## 月別件数",
        md_table(["月", "件数"], count_table(month_counts)),
        "",
        "## 3ヶ月以上発生しなかった期間",
        md_table(
            ["前回買付想定日", "次回買付想定日", "暦日数", "営業日数"],
            [[row["from"], row["to"], row["calendar_days"], row["business_days"]] for row in long_gaps] or [["-", "-", "-", "-"]],
        ),
        "",
        "## 2024〜2026 発生頻度",
        md_table(
            ["項目", "値"],
            [
                ["件数", len(recent)],
                ["ユニーク買付想定日数", recent["buy_date"].dt.date.astype(str).nunique()],
                ["月平均件数", fnum(len(recent) / max(recent["buy_month"].nunique(), 1)) if len(recent) else "0"],
                ["対象月数", recent["buy_month"].nunique()],
            ],
        ),
        "",
        "## 2026年 発生済み日一覧",
        md_table(
            ["発生日", "買付想定日", "コード", "銘柄名", "買付価格", "100株最大損失"],
            [
                [
                    row["signal_date"].date().isoformat(),
                    row["buy_date"].date().isoformat(),
                    row["code"],
                    row["name"],
                    fnum(row["buy_price"]),
                    fnum(row["strategy_hundred_max_loss_yen"]),
                ]
                for _, row in y2026.iterrows()
            ]
            or [["-", "-", "-", "-", "-", "-"]],
        ),
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    args = parse_args()
    signals = load_new_100share_signals(args.trades)
    calendar = trading_calendar(args.daily)
    write_signal_csv(args.signal_csv, signals, calendar)
    write_signal_report(args.signal_report, signals, calendar)
    write_frequency_report(args.frequency_report, signals, calendar)
    print(f"signals: {len(signals)}")
    print(f"first_signal_date: {signals['signal_date'].min().date().isoformat() if len(signals) else '-'}")
    print(f"first_buy_date: {signals['buy_date'].min().date().isoformat() if len(signals) else '-'}")
    print(f"wrote: {args.signal_report}")
    print(f"wrote: {args.signal_csv}")
    print(f"wrote: {args.frequency_report}")


if __name__ == "__main__":
    main()
