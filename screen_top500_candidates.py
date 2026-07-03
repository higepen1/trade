#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
from pathlib import Path

import pandas as pd

from research_ab_candidates import generate_observations, has_flag


DEFAULT_INPUT = Path("data/jp_stocks_daily_yfinance_top500.csv")
DEFAULT_TOP500 = Path("data/jp_stocks_top500.csv")
DEFAULT_REPORT = Path("output/top500_screening_report.md")
DEFAULT_RESULTS = Path("output/top500_screening_results.csv")
DEFAULT_PRIORITY = Path("output/top500_tradingview_priority_watchlist.txt")
DEFAULT_ERRORS = Path("data/jp_stocks_daily_yfinance_top500_errors.csv")


CURRENT_WATCH_CODES = {"6702", "6752", "6762", "6963", "6971", "8802", "9104", "9107", "6501"}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="top500日足CSVからA'/B/C候補を抽出します。")
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--top500", type=Path, default=DEFAULT_TOP500)
    parser.add_argument("--errors", type=Path, default=DEFAULT_ERRORS)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--results", type=Path, default=DEFAULT_RESULTS)
    parser.add_argument("--priority-watchlist", type=Path, default=DEFAULT_PRIORITY)
    parser.add_argument("--priority-size", type=int, default=30)
    return parser.parse_args()


def md_table(headers: list[str], rows: list[list[object]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "| " + " | ".join("---" if index == 0 else "---:" for index in range(len(headers))) + " |"]
    for row in rows:
        lines.append("| " + " | ".join(str(item).replace("|", "\\|") for item in row) + " |")
    return "\n".join(lines)


def read_csv_count(path: Path) -> int:
    if not path.exists():
        return 0
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return max(sum(1 for _ in csv.DictReader(handle)), 0)


def read_daily_code_count(path: Path) -> int:
    if not path.exists():
        return 0
    df = pd.read_csv(path, dtype={"code": str}, usecols=["code"], low_memory=False)
    return int(df["code"].nunique())


def latest_observations(input_path: Path):
    observations, metadata = generate_observations(input_path, 20)
    if not observations:
        return [], metadata
    latest_date = max(item.date for item in observations)
    latest = [item for item in observations if item.date == latest_date]
    return latest, metadata


def score_row(item) -> tuple[int, float, float, float]:
    risk = float(item.risk_pct) if item.risk_pct != "" else 999.0
    type_score = 0
    if has_flag(item, "A'"):
        type_score = 4
    elif has_flag(item, "B1"):
        type_score = 3
    elif has_flag(item, "B2"):
        type_score = 2
    elif item.candidate_type == "C":
        type_score = 1
    return (type_score, float(item.score), float(item.upside_pct), -risk)


def write_results(path: Path, rows) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "date",
        "code",
        "symbol",
        "name",
        "candidate_type",
        "pattern_flags",
        "score",
        "weekly_ok",
        "middle_recovery_ok",
        "e_days_elapsed",
        "entry_price",
        "current_price",
        "risk_pct",
        "upside_pct",
        "stop_near",
        "large_bearish_recent",
        "decision_hint",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for item in rows:
            writer.writerow(
                {
                    "date": item.date,
                    "code": item.code,
                    "symbol": f"TSE:{item.code}",
                    "name": item.name,
                    "candidate_type": item.candidate_type,
                    "pattern_flags": item.pattern_flags,
                    "score": item.score,
                    "weekly_ok": item.weekly_ok,
                    "middle_recovery_ok": item.middle_recovery_ok,
                    "e_days_elapsed": item.e_days_elapsed,
                    "entry_price": item.entry_price,
                    "current_price": item.current_price,
                    "risk_pct": item.risk_pct,
                    "upside_pct": item.upside_pct,
                    "stop_near": item.stop_near,
                    "large_bearish_recent": item.large_bearish_recent,
                    "decision_hint": decision_hint(item),
                }
            )


def decision_hint(item) -> str:
    if has_flag(item, "A'"):
        return "TradingView最優先確認"
    if has_flag(item, "B1"):
        return "E維持の準候補"
    if has_flag(item, "B2"):
        return "セットアップ監視"
    if item.candidate_type == "C":
        return "紙のみ/除外条件確認"
    return "除外"


def write_priority(path: Path, rows, size: int) -> list:
    candidates = [item for item in rows if has_flag(item, "A'") or has_flag(item, "B1") or has_flag(item, "B2")]
    candidates = sorted(candidates, key=score_row, reverse=True)[:size]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(f"TSE:{item.code}" for item in candidates) + ("\n" if candidates else ""), encoding="utf-8")
    return candidates


def write_report(path: Path, rows, priority, metadata: dict[str, object], top500_count: int, error_count: int) -> None:
    a_prime = [item for item in rows if has_flag(item, "A'")]
    b = [item for item in rows if has_flag(item, "B1") or has_flag(item, "B2")]
    c = [item for item in rows if item.candidate_type == "C"]
    excluded_count = top500_count - len({item.code for item in rows})
    existing_overlap = [item for item in priority if item.code in CURRENT_WATCH_CODES]
    new_items = [item for item in priority if item.code not in CURRENT_WATCH_CODES]
    top20 = sorted([item for item in rows if has_flag(item, "A'") or has_flag(item, "B1") or has_flag(item, "B2")], key=score_row, reverse=True)[:20]
    exclude_rows = sorted(c, key=score_row, reverse=True)[:20]

    lines = [
        "# top500 スクリーニング結果",
        "",
        "## サマリー",
        "",
        md_table(
            ["項目", "値"],
            [
                ["対象銘柄数", top500_count],
                ["データ取得成功件数", metadata.get("daily_code_count", metadata.get("code_count", 0))],
                ["データ取得失敗件数", error_count],
                ["A'候補件数", len(a_prime)],
                ["B候補件数", len(b)],
                ["C候補件数", len(c)],
                ["除外件数", max(excluded_count, 0)],
                ["TradingView優先銘柄数", len(priority)],
                ["観測最新日", max((item.date for item in rows), default="-")],
            ],
        ),
        "",
        "## 上位候補20銘柄",
        "",
        md_table(
            ["順位", "コード", "銘柄名", "分類", "score", "週足", "中期", "E経過", "現在値", "risk%", "upside%", "確認"],
            [
                [
                    index,
                    f"TSE:{item.code}",
                    item.name,
                    item.candidate_type,
                    item.score,
                    item.weekly_ok,
                    item.middle_recovery_ok,
                    item.e_days_elapsed,
                    item.current_price,
                    item.risk_pct,
                    item.upside_pct,
                    decision_hint(item),
                ]
                for index, item in enumerate(top20, start=1)
            ],
        ),
        "",
        "## TradingViewで見るべき優先銘柄",
        "",
        md_table(
            ["コード", "銘柄名", "分類", "確認"],
            [[f"TSE:{item.code}", item.name, item.candidate_type, decision_hint(item)] for item in priority],
        ),
        "",
        "## 現在の既存監視銘柄との重複",
        "",
        md_table(
            ["コード", "銘柄名", "分類"],
            [[f"TSE:{item.code}", item.name, item.candidate_type] for item in existing_overlap] or [["-", "-", "-"]],
        ),
        "",
        "## 新規で追加すべき銘柄",
        "",
        md_table(
            ["コード", "銘柄名", "分類", "確認"],
            [[f"TSE:{item.code}", item.name, item.candidate_type, decision_hint(item)] for item in new_items[:30]] or [["-", "-", "-", "-"]],
        ),
        "",
        "## 除外すべき銘柄（上位20）",
        "",
        md_table(
            ["コード", "銘柄名", "理由", "週足", "中期", "risk%", "upside%"],
            [[f"TSE:{item.code}", item.name, item.pattern_flags, item.weekly_ok, item.middle_recovery_ok, item.risk_pct, item.upside_pct] for item in exclude_rows],
        ),
        "",
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    args = parse_args()
    rows, metadata = latest_observations(args.input)
    metadata["daily_code_count"] = read_daily_code_count(args.input)
    top500_count = read_csv_count(args.top500)
    error_count = read_csv_count(args.errors)
    rows = sorted(rows, key=score_row, reverse=True)
    write_results(args.results, rows)
    priority = write_priority(args.priority_watchlist, rows, args.priority_size)
    write_report(args.report, rows, priority, metadata, top500_count, error_count)
    print(f"対象銘柄数: {top500_count}")
    print(f"データ取得成功件数: {metadata.get('daily_code_count', metadata.get('code_count', 0))}")
    print(f"データ取得失敗件数: {error_count}")
    a_prime_count = sum(1 for item in rows if has_flag(item, "A'"))
    print(f"A'候補件数: {a_prime_count}")
    print(f"B候補件数: {sum(1 for item in rows if has_flag(item, 'B1') or has_flag(item, 'B2'))}")
    print(f"TradingView優先銘柄数: {len(priority)}")
    print(f"出力しました: {args.report}")
    print(f"出力しました: {args.results}")
    print(f"出力しました: {args.priority_watchlist}")


if __name__ == "__main__":
    main()
