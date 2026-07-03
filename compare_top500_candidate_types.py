#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
from pathlib import Path
from statistics import mean, median

import pandas as pd

from research_ab_candidates import add_indicators, classify, d, f2, outcome


DEFAULT_INPUT = Path("data/jp_stocks_daily_yfinance_top500.csv")
DEFAULT_REPORT = Path("output/top500_candidate_type_comparison.md")
DEFAULT_RESULTS = Path("output/top500_candidate_type_comparison.csv")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="top500検証のA/A'/B1/B2/C/除外を重複なしで比較します。")
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--results", type=Path, default=DEFAULT_RESULTS)
    return parser.parse_args()


def exclusive_type(flags: list[str], primary: str) -> str:
    if "A" in flags:
        return "A候補"
    if "A'" in flags:
        return "A’候補"
    if "B1" in flags:
        return "B1候補"
    if "B2" in flags:
        return "B2候補"
    if primary == "C" or any(flag.startswith("C:") for flag in flags):
        return "C候補"
    return "除外候補"


def generate_rows(input_path: Path) -> tuple[list[dict[str, object]], dict[str, object]]:
    df = pd.read_csv(input_path, parse_dates=["date"], dtype={"code": str}, low_memory=False)
    rows: list[dict[str, object]] = []
    metadata = {
        "input_path": str(input_path),
        "data_start": df["date"].min().date().isoformat(),
        "data_end": df["date"].max().date().isoformat(),
        "code_count": int(df["code"].nunique()),
        "row_count": int(len(df)),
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

        for i, item in g.iterrows():
            if i < 80:
                previous_buy_candidate = bool(item["score"] >= 3) if not pd.isna(item["score"]) else False
                continue

            buy_candidate = bool(item["score"] >= 3)
            candidate_trigger = buy_candidate and not previous_buy_candidate
            previous_buy_candidate = buy_candidate

            if setup_active and setup_index is not None and i - setup_index > 20:
                setup_active = False
                setup_high = setup_low = None
                setup_index = None

            if candidate_trigger and not setup_active and not position_active:
                setup_active = True
                setup_high = float(item["high"])
                setup_low = float(item["low"])
                setup_index = i

            entry_signal = bool(setup_active and setup_index is not None and i > setup_index and float(item["close"]) > float(setup_high))
            if entry_signal:
                entry_price = float(item["close"])
                stop_price = min(float(setup_low), entry_price - float(item["atr"]) * 2)
                target_price = entry_price * 1.10
                entry_index = i
                position_active = True
                setup_active = False
                setup_high = setup_low = None
                setup_index = None

            if position_active and entry_index is not None and i > entry_index:
                if float(item["close"]) < float(stop_price) or float(item["close"]) >= float(target_price):
                    position_active = False

            has_e = bool(position_active or entry_signal)
            e_days = i - entry_index if has_e and entry_index is not None else None
            current = float(item["close"])
            risk = ((entry_price - stop_price) / entry_price * 100) if has_e and entry_price and stop_price else None
            upside = float(item["upside_pct"]) if not pd.isna(item["upside_pct"]) else float("nan")
            weekly_ok = bool(item["weekly_ok"]) if not pd.isna(item["weekly_ok"]) else False
            middle_ok = bool(item["middle_recovery_ok"]) if not pd.isna(item["middle_recovery_ok"]) else False
            liquid_ok = bool(item["trading_value"] >= 100_000_000 and item["avg_trading_value_20d"] >= 50_000_000)
            stop_near = bool(has_e and stop_price and abs(current - stop_price) / stop_price * 100 <= 3)
            setup_good = bool(setup_active and buy_candidate and weekly_ok and middle_ok and upside >= 10 and liquid_ok)
            large_bear = bool(item["large_bearish_recent"])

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
            out = outcome(g, i, current, entry_price if has_e else None, target_price if has_e else None, 20)
            rows.append(
                {
                    "date": item["date"].date().isoformat(),
                    "code": str(item["code"]),
                    "name": str(item["name"]),
                    "exclusive_type": exclusive_type(flags, primary),
                    "primary_type": primary,
                    "pattern_flags": ";".join(flags),
                    "score": int(item["score"]),
                    "weekly_ok": "OK" if weekly_ok else "NG",
                    "middle_recovery_ok": "OK" if middle_ok else "NG",
                    "e_days_elapsed": e_days if e_days is not None else "",
                    "entry_price": f2(entry_price) if has_e and entry_price else "",
                    "current_price": f2(current),
                    "risk_pct": f2(risk),
                    "upside_pct": f2(upside),
                    **out,
                }
            )
    return rows, metadata


def pct_rate(count: int, total: int) -> str:
    return "-" if total == 0 else f"{count / total * 100:.2f}%"


def fmt(value: float | None) -> str:
    return "-" if value is None else f"{value:.2f}%"


def stats(rows: list[dict[str, object]]) -> list[object]:
    returns = [d(row["ret_20d_pct"]) for row in rows if d(row["ret_20d_pct"]) is not None]
    losses = [d(row["max_loss_20d_pct"]) for row in rows if d(row["max_loss_20d_pct"]) is not None]
    return [
        len(rows),
        fmt(mean(returns) if returns else None),
        pct_rate(sum(1 for value in returns if value > 0), len(returns)),
        pct_rate(sum(1 for row in rows if row["hit_plus_10"] is True), len(rows)),
        pct_rate(sum(1 for row in rows if row["hit_minus_8"] is True), len(rows)),
        fmt(mean(losses) if losses else None),
        fmt(median(losses) if losses else None),
    ]


def md_table(headers: list[str], rows: list[list[object]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "| " + " | ".join("---" if index == 0 else "---:" for index in range(len(headers))) + " |"]
    for row in rows:
        lines.append("| " + " | ".join(str(item).replace("|", "\\|") for item in row) + " |")
    return "\n".join(lines)


def write_csv(path: Path, rows: list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()) if rows else [])
        writer.writeheader()
        writer.writerows(rows)


def write_report(path: Path, rows: list[dict[str, object]], metadata: dict[str, object]) -> None:
    order = ["A候補", "A’候補", "B1候補", "B2候補", "C候補", "除外候補"]
    grouped = {label: [row for row in rows if row["exclusive_type"] == label] for label in order}
    lines = [
        "# top500候補タイプ別 比較レポート",
        "",
        "Aを最優先にした重複なし区分で比較しています。例: A候補はA’条件も満たす場合がありますが、この表ではA候補だけに数えます。",
        "",
        md_table(
            ["項目", "値"],
            [
                ["入力CSV", f"`{metadata['input_path']}`"],
                ["データ期間", f"{metadata['data_start']} 〜 {metadata['data_end']}"],
                ["対象銘柄数", metadata["code_count"]],
                ["日足行数", metadata["row_count"]],
                ["比較観測点数", len(rows)],
            ],
        ),
        "",
        "## 比較表",
        "",
        md_table(
            ["区分", "件数", "20日平均リターン", "プラス率", "+10%到達率", "-8%到達率", "平均最大含み損", "中央値最大含み損"],
            [[label] + stats(grouped[label]) for label in order],
        ),
        "",
        "## 読み取り",
        "",
        "- A候補は件数が少ないが、除外候補やC候補より20日平均リターンとプラス率が高い。",
        "- A’候補はA候補より条件を少し緩めた区分で、件数と成績のバランスが最も見やすい。",
        "- B2候補はE未発生のセットアップ監視なので、成績は良くても実弾ではなくTradingView確認待ちとして扱う。",
        "- C候補と除外候補は母数が大きく、平均だけで判断せず、除外理由別に分ける余地がある。",
        "",
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    args = parse_args()
    rows, metadata = generate_rows(args.input)
    write_csv(args.results, rows)
    write_report(args.report, rows, metadata)
    print(f"比較観測点数: {len(rows)}")
    print(f"出力しました: {args.report}")
    print(f"出力しました: {args.results}")


if __name__ == "__main__":
    main()
