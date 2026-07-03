#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
from dataclasses import asdict
from datetime import timedelta
from pathlib import Path
from typing import Iterable

import pandas as pd

from research_ab_candidates import Observation, add_indicators, generate_observations, has_flag


DEFAULT_INPUT = Path("data/jp_stocks_daily_yfinance_top500_longterm.csv")
DEFAULT_TOP500 = Path("data/jp_stocks_top500_longterm.csv")
DEFAULT_HOLDING_CODE = "3769"
DEFAULT_OUTPUT_DIR = Path("output")


HOLDINGS = {
    "3769": {
        "name": "GMOペイメントゲートウェイ",
        "shares": 20,
        "buy_price": 8320.0,
        "entry_price": 8288.0,
        "target_price": 9117.0,
        "stop_price": 7576.0,
        "account": "特定口座想定",
        "note": "E価格再回復パターンの小ロット実弾検証",
    }
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="新主力100株戦略を含む日次スイング候補レポートを生成します。")
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--top500", type=Path, default=DEFAULT_TOP500)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--date", default="", help="指定しない場合は入力データの最新日を使用します。")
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


def latest_observations(input_path: Path, target_date: str = "") -> tuple[list[Observation], dict[str, object], str]:
    observations, metadata = generate_observations(input_path, 20)
    if not observations:
        return [], metadata, target_date
    latest_date = target_date or max(item.date for item in observations)
    rows = [item for item in observations if item.date == latest_date]
    return rows, metadata, latest_date


def build_latest_features(input_path: Path, latest_date: str) -> pd.DataFrame:
    raw = pd.read_csv(input_path, dtype={"code": str}, parse_dates=["date"], low_memory=False)
    frames = []
    for _, g in raw.groupby("code", sort=False):
        x = add_indicators(g).sort_values("date").copy()
        x["vol_avg20"] = x["volume"].rolling(20).mean()
        x["ret5_pct"] = x["close"].pct_change(5) * 100
        x["prev_close"] = x["close"].shift(1)
        x["buy_bullish_candle"] = x["close"] > x["open"]
        x["volume_ge_20d_avg"] = x["volume"] >= x["vol_avg20"]
        x["change_1d_pct"] = (x["close"] / x["prev_close"] - 1) * 100
        frames.append(x)
    all_features = pd.concat(frames, ignore_index=True)
    return all_features[all_features["date"].dt.date.astype(str).eq(latest_date)].copy()


def feature_map(features: pd.DataFrame) -> dict[str, pd.Series]:
    return {str(row.code): row for row in features.itertuples(index=False)}


def safe_float(value: object) -> float | None:
    if value == "" or value is None:
        return None
    try:
        if pd.isna(value):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def is_next_day_a_prime(item: Observation) -> bool:
    return has_flag(item, "A'") and item.e_days_elapsed != "" and int(item.e_days_elapsed) == 1


def hundred_loss(item: Observation) -> float | None:
    entry = safe_float(item.current_price)
    stop = safe_float(item.stop_price)
    if entry is None or stop is None:
        return None
    return max(entry - stop, 0) * 100


def hundred_amount(item: Observation) -> float:
    return float(item.current_price) * 100


def e_premium(item: Observation) -> float | None:
    current = safe_float(item.current_price)
    entry = safe_float(item.entry_price)
    if current is None or entry in (None, 0):
        return None
    return (current / entry - 1) * 100


def exit_due_date(latest_date: str, trading_days: Iterable[str]) -> str:
    dates = sorted(pd.Timestamp(d).date() for d in trading_days if pd.Timestamp(d).date() > pd.Timestamp(latest_date).date())
    if len(dates) >= 5:
        return dates[4].isoformat()
    return (pd.Timestamp(latest_date).date() + timedelta(days=7)).isoformat()


def warning_flags(item: Observation, frow: pd.Series | None, *, has_existing_position: bool) -> list[str]:
    flags = []
    ep = e_premium(item)
    if frow is not None:
        entry = safe_float(item.entry_price)
        if entry:
            open_premium = (float(frow.open) / entry - 1) * 100
            if open_premium >= 3:
                flags.append("寄りE+3%以上")
        if not bool(getattr(frow, "buy_bullish_candle", False)):
            flags.append("確認日陰線")
        if not bool(getattr(frow, "volume_ge_20d_avg", False)):
            flags.append("出来高20日平均未満")
        ret5 = safe_float(getattr(frow, "ret5_pct", ""))
        if ret5 is not None and ret5 >= 15:
            flags.append("直近5日急騰")
    if ep is not None and ep >= 5:
        flags.append("E価格から上に飛びすぎ")
    if has_existing_position:
        flags.append("既存ポジションあり")
    flags.append("決算日接近未確認")
    return flags


def reject_reasons(item: Observation, frow: pd.Series | None, *, has_existing_position: bool) -> list[str]:
    reasons = []
    if item.entry_price != "" and float(item.current_price) < float(item.entry_price):
        reasons.append("E価格割れ")
    if item.middle_recovery_ok != "OK":
        reasons.append("中期回復NG")
    if item.weekly_ok != "OK":
        reasons.append("週足NG")
    risk = safe_float(item.risk_pct)
    if risk is not None and risk >= 10:
        reasons.append("risk_pct>=10")
    if float(item.upside_pct) < 10:
        reasons.append("upside_pct<10")
    loss = hundred_loss(item)
    if loss is not None and loss > 20_000 and float(item.current_price) > 2500:
        reasons.append("100株損失2万円超かつ高株価")
    ep = e_premium(item)
    if ep is not None and ep >= 5:
        reasons.append("E価格から上に飛びすぎ")
    return reasons


def is_new_100share_candidate(item: Observation) -> bool:
    loss = hundred_loss(item)
    risk = safe_float(item.risk_pct)
    return (
        is_next_day_a_prime(item)
        and 1000 <= float(item.current_price) < 2500
        and loss is not None
        and loss <= 20_000
        and risk is not None
        and risk < 10
        and float(item.upside_pct) >= 10
        and item.weekly_ok == "OK"
        and item.middle_recovery_ok == "OK"
        and item.entry_price != ""
        and float(item.current_price) >= float(item.entry_price)
    )


def is_normal_a_prime(item: Observation) -> bool:
    return is_next_day_a_prime(item) and not is_new_100share_candidate(item)


def lot_recommendation(item: Observation, flags: list[str], reasons: list[str]) -> tuple[str, str]:
    if reasons:
        return "不可", "見送り"
    loss = hundred_loss(item)
    heavy = loss is not None and loss >= 15_000
    serious_flags = [flag for flag in flags if flag in {"寄りE+3%以上", "確認日陰線", "既存ポジションあり", "E価格から上に飛びすぎ"}]
    if is_new_100share_candidate(item) and not serious_flags and not heavy:
        return "可", "100株"
    if is_new_100share_candidate(item):
        return "条件付き", "最大損失1万円方式"
    if is_next_day_a_prime(item):
        return "不可", "最大損失1万円方式"
    return "不可", "見送り"


def candidate_record(item: Observation, frow: pd.Series | None, latest_date: str, trading_days: list[str], *, has_existing_position: bool, category: str) -> dict[str, object]:
    flags = warning_flags(item, frow, has_existing_position=has_existing_position)
    reasons = reject_reasons(item, frow, has_existing_position=has_existing_position)
    can100, lot = lot_recommendation(item, flags, reasons)
    stop = safe_float(item.stop_price)
    target = float(item.current_price) * 1.10 if item.entry_price != "" and item.current_price != "" else None
    return {
        "date": latest_date,
        "category": category,
        "code": item.code,
        "symbol": f"TSE:{item.code}",
        "name": item.name,
        "candidate_type": item.candidate_type,
        "pattern_flags": item.pattern_flags,
        "score": item.score,
        "close": fnum(item.current_price),
        "entry_price": fnum(item.entry_price),
        "stop_price": fnum(stop),
        "target_price": fnum(target),
        "stock_price": fnum(item.current_price),
        "hundred_amount": fnum(hundred_amount(item)),
        "hundred_max_loss": fnum(hundred_loss(item)),
        "risk_pct": fpct(item.risk_pct),
        "upside_pct": fpct(item.upside_pct),
        "e_premium_pct": fpct(e_premium(item)),
        "exit_due_date": exit_due_date(latest_date, trading_days),
        "weekly_ok": item.weekly_ok,
        "middle_recovery_ok": item.middle_recovery_ok,
        "e_days_elapsed": item.e_days_elapsed,
        "hundred_share_allowed": can100,
        "recommended_lot": lot,
        "warning_flags": ";".join(flags),
        "reject_reasons": ";".join(reasons),
    }


def sort_key(item: Observation) -> tuple[int, float, float, float]:
    rank = 0
    if is_new_100share_candidate(item):
        rank = 5
    elif is_normal_a_prime(item):
        rank = 4
    elif has_flag(item, "B1"):
        rank = 3
    elif has_flag(item, "B2"):
        rank = 2
    elif item.candidate_type == "C":
        rank = 1
    risk = safe_float(item.risk_pct)
    return (rank, int(item.score), float(item.upside_pct), -(risk if risk is not None else 999))


def build_records(rows: list[Observation], features: pd.DataFrame, latest_date: str, input_path: Path) -> tuple[list[dict[str, object]], dict[str, list[dict[str, object]]]]:
    fmap = feature_map(features)
    raw_dates = pd.read_csv(input_path, usecols=["date"], parse_dates=["date"])
    trading_days = sorted(raw_dates["date"].dt.date.astype(str).unique().tolist())
    has_existing_position = bool(HOLDINGS)

    buckets: dict[str, list[dict[str, object]]] = {
        "new_100share": [],
        "normal_a_prime": [],
        "watch": [],
        "reject": [],
    }
    all_records = []
    for item in sorted(rows, key=sort_key, reverse=True):
        frow = fmap.get(item.code)
        if is_new_100share_candidate(item):
            cat = "新主力100株候補"
            key = "new_100share"
        elif is_normal_a_prime(item):
            cat = "通常A’候補"
            key = "normal_a_prime"
        elif has_flag(item, "B1") or has_flag(item, "B2"):
            cat = "監視候補"
            key = "watch"
        elif item.candidate_type == "C":
            cat = "見送り候補"
            key = "reject"
        else:
            continue
        rec = candidate_record(item, frow, latest_date, trading_days, has_existing_position=has_existing_position, category=cat)
        all_records.append(rec)
        buckets[key].append(rec)
    return all_records, buckets


def write_csv(path: Path, records: list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "date", "category", "code", "symbol", "name", "candidate_type", "pattern_flags", "score",
        "close", "entry_price", "stop_price", "target_price", "stock_price", "hundred_amount",
        "hundred_max_loss", "risk_pct", "upside_pct", "e_premium_pct", "exit_due_date",
        "weekly_ok", "middle_recovery_ok", "e_days_elapsed", "hundred_share_allowed",
        "recommended_lot", "warning_flags", "reject_reasons",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(records)


def rows_for_table(records: list[dict[str, object]], limit: int = 30) -> list[list[object]]:
    keys = [
        "code", "name", "close", "entry_price", "stop_price", "target_price", "hundred_amount",
        "hundred_max_loss", "risk_pct", "upside_pct", "e_premium_pct", "exit_due_date",
        "weekly_ok", "middle_recovery_ok", "hundred_share_allowed", "recommended_lot",
        "warning_flags", "reject_reasons",
    ]
    return [[record.get(key, "") for key in keys] for record in records[:limit]] or [["-", "-", "-", "-", "-", "-", "-", "-", "-", "-", "-", "-", "-", "-", "-", "-", "-", "-"]]


def holding_rows(rows: list[Observation], features: pd.DataFrame, latest_date: str) -> list[dict[str, object]]:
    by_code = {item.code: item for item in rows}
    fmap = feature_map(features)
    out = []
    for code, holding in HOLDINGS.items():
        obs = by_code.get(code)
        frow = fmap.get(code)
        close = float(obs.current_price) if obs else (float(frow.close) if frow is not None else "")
        pnl = (close - holding["buy_price"]) * holding["shares"] if close != "" else ""
        e_diff = close - holding["entry_price"] if close != "" else ""
        target_left = holding["target_price"] - close if close != "" else ""
        stop_room = close - holding["stop_price"] if close != "" else ""
        if close != "" and close >= holding["target_price"] * 0.985:
            decision = "利確検討"
        elif close != "" and close >= holding["entry_price"] and (not obs or obs.middle_recovery_ok == "OK"):
            decision = "継続"
        elif close != "" and close < holding["entry_price"] and obs and obs.middle_recovery_ok == "NG":
            decision = "撤退検討"
        else:
            decision = "警戒"
        out.append(
            {
                "date": latest_date,
                "code": code,
                "name": holding["name"],
                "shares": holding["shares"],
                "buy_price": fnum(holding["buy_price"]),
                "close": fnum(close),
                "pnl": fnum(pnl),
                "entry_price": fnum(holding["entry_price"]),
                "entry_maintained": "OK" if close != "" and close >= holding["entry_price"] else "NG",
                "middle_recovery_ok": obs.middle_recovery_ok if obs else "",
                "target_price": fnum(holding["target_price"]),
                "target_left": fnum(target_left),
                "stop_price": fnum(holding["stop_price"]),
                "stop_room": fnum(stop_room),
                "decision": decision,
                "note": "5営業日ルールは新規100株戦略用。3769には機械的に適用しない。",
            }
        )
    return out


def write_holding_status(path: Path, rows: list[dict[str, object]]) -> None:
    lines = [
        f"# 保有銘柄ステータス {rows[0]['date'] if rows else ''}",
        "",
        md_table(
            ["コード", "銘柄", "株数", "買値", "終値", "評価損益", "E価格", "E維持", "中期", "利確", "残り", "損切り", "余裕", "判断"],
            [[r["code"], r["name"], r["shares"], r["buy_price"], r["close"], r["pnl"], r["entry_price"], r["entry_maintained"], r["middle_recovery_ok"], r["target_price"], r["target_left"], r["stop_price"], r["stop_room"], r["decision"]] for r in rows],
        ),
        "",
        *[f"- {r['code']}: {r['note']}" for r in rows],
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_candidate_report(path: Path, latest_date: str, buckets: dict[str, list[dict[str, object]]], holdings: list[dict[str, object]]) -> None:
    headers = ["コード", "銘柄", "終値", "E価格", "損切り", "利確", "100株購入額", "100株最大損失", "risk", "upside", "E乖離", "5日退出", "週足", "中期", "100株可否", "推奨ロット", "警戒フラグ", "見送り理由"]
    can100 = [r for r in buckets["new_100share"] if r["hundred_share_allowed"] == "可"]
    max_loss_10k = [r for r in buckets["new_100share"] + buckets["normal_a_prime"] if r["recommended_lot"] == "最大損失1万円方式"]
    lines = [
        f"# {latest_date} 日本株スイング日次候補",
        "",
        "## 1. 本日の新主力100株候補",
        md_table(headers, rows_for_table(buckets["new_100share"])),
        "",
        "## 2. 100株許可候補",
        md_table(headers, rows_for_table(can100)),
        "",
        "## 3. 最大損失1万円方式候補",
        md_table(headers, rows_for_table(max_loss_10k)),
        "",
        "## 4. 通常A’候補",
        md_table(headers, rows_for_table(buckets["normal_a_prime"])),
        "",
        "## 5. 見送り候補",
        md_table(headers, rows_for_table(buckets["reject"], limit=40)),
        "",
        "## 6. 既存保有の判断",
        md_table(
            ["コード", "銘柄", "株数", "買値", "終値", "評価損益", "E維持", "中期", "判断"],
            [[r["code"], r["name"], r["shares"], r["buy_price"], r["close"], r["pnl"], r["entry_maintained"], r["middle_recovery_ok"], r["decision"]] for r in holdings],
        ),
        "",
        "## 7. 明日の監視優先順位",
        md_table(["順位", "コード", "銘柄", "区分", "推奨ロット", "警戒"], [[i, r["code"], r["name"], r["category"], r["recommended_lot"], r["warning_flags"]] for i, r in enumerate((buckets["new_100share"] + buckets["normal_a_prime"] + buckets["watch"])[:20], start=1)] or [["-", "-", "-", "-", "-", "-"]]),
        "",
        "## 8. TradingViewで確認すべき銘柄",
        ",".join(f"TSE:{r['code']}" for r in (buckets["new_100share"] + buckets["normal_a_prime"] + buckets["watch"])[:30]),
        "",
        "## 9. 注文する場合の条件",
        "- 新主力100株候補に該当",
        "- E価格を終値・寄り付きで維持",
        "- 寄り付きがE価格+3%以上に飛んでいない",
        "- 既存ポジションとリスクが重なりすぎない",
        "- 100株最大損失2万円以下。迷う場合は最大損失1万円方式に落とす",
        "",
        "## 10. 注文しない条件",
        "- E価格割れ",
        "- 中期回復NGまたは週足NG",
        "- risk_pct >= 10 または upside_pct < 10",
        "- 寄り付きで高く飛びすぎ",
        "- 既存ポジションとリスクが重なりすぎる",
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_summary(path: Path, latest_date: str, buckets: dict[str, list[dict[str, object]]], holdings: list[dict[str, object]]) -> None:
    can100 = [r for r in buckets["new_100share"] if r["hundred_share_allowed"] == "可"]
    max_loss_10k = [r for r in buckets["new_100share"] + buckets["normal_a_prime"] if r["recommended_lot"] == "最大損失1万円方式"]
    lines = [
        f"# 日次判断サマリー {latest_date}",
        "",
        md_table(
            ["項目", "件数/内容"],
            [
                ["本日の新主力100株候補", len(buckets["new_100share"])],
                ["100株許可候補", len(can100)],
                ["最大損失1万円方式候補", len(max_loss_10k)],
                ["通常A’候補", len(buckets["normal_a_prime"])],
                ["見送り候補", len(buckets["reject"])],
                ["既存保有判断", "; ".join(f"{r['code']} {r['decision']}" for r in holdings)],
            ],
        ),
        "",
        "## 最終判断",
        f"- 100株許可候補: {', '.join(r['code'] for r in can100) or 'なし'}",
        f"- 最大損失1万円方式候補: {', '.join(r['code'] for r in max_loss_10k) or 'なし'}",
        f"- 通常A’候補: {', '.join(r['code'] for r in buckets['normal_a_prime']) or 'なし'}",
        f"- 見送り候補上位: {', '.join(r['code'] for r in buckets['reject'][:10]) or 'なし'}",
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_watchlist(path: Path, buckets: dict[str, list[dict[str, object]]], holdings: list[dict[str, object]]) -> None:
    codes = [r["code"] for r in holdings] + [r["code"] for r in buckets["new_100share"] + buckets["normal_a_prime"] + buckets["watch"]]
    seen = set()
    ordered = []
    for code in codes:
        if code in seen:
            continue
        seen.add(code)
        ordered.append(f"TSE:{code}")
    path.write_text("\n".join(ordered[:30]) + ("\n" if ordered else ""), encoding="utf-8")


def main() -> None:
    args = parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    rows, metadata, latest_date = latest_observations(args.input, args.date)
    if not rows:
        raise SystemExit("対象日の観測データがありません。")
    features = build_latest_features(args.input, latest_date)
    records, buckets = build_records(rows, features, latest_date, args.input)
    holdings = holding_rows(rows, features, latest_date)

    csv_path = args.output_dir / f"today_swing_candidates_{latest_date}.csv"
    report_path = args.output_dir / f"today_swing_candidates_{latest_date}.md"
    summary_path = args.output_dir / f"daily_decision_summary_{latest_date}.md"
    holding_path = args.output_dir / f"holding_status_{latest_date}.md"
    watchlist_path = args.output_dir / f"tradingview_watchlist_{latest_date}.txt"

    write_csv(csv_path, records)
    write_candidate_report(report_path, latest_date, buckets, holdings)
    write_summary(summary_path, latest_date, buckets, holdings)
    write_holding_status(holding_path, holdings)
    write_watchlist(watchlist_path, buckets, holdings)

    print(f"latest_date: {latest_date}")
    print(f"observations: {len(rows)}")
    print(f"new_100share: {len(buckets['new_100share'])}")
    print(f"normal_a_prime: {len(buckets['normal_a_prime'])}")
    print(f"watch: {len(buckets['watch'])}")
    print(f"reject: {len(buckets['reject'])}")
    print(f"wrote: {report_path}")
    print(f"wrote: {csv_path}")
    print(f"wrote: {summary_path}")
    print(f"wrote: {holding_path}")
    print(f"wrote: {watchlist_path}")


if __name__ == "__main__":
    main()
