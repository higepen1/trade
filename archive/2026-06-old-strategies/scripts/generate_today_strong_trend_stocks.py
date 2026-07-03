#!/usr/bin/env python3
from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

from validate_trend_score_top500 import DEFAULT_DAILY, danger_flags, load_daily, md_table, score_row


OUT_DIR = Path("output")
DISPLAY_LIMIT = 60

OUTPUT_COLUMNS = [
    "code",
    "name",
    "close",
    "trend_score",
    "rank",
    "action",
    "reason",
    "category",
    "strong_trend_score",
    "strong_trend_flags",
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
    "hundred_amount",
    "hundred_loss_8pct",
    "shares_for_10k_loss",
    "recommended_lot",
    "recommended_exit_rule",
]


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="最新日の強トレンド銘柄を抽出します。")
    p.add_argument("--daily", type=Path, default=DEFAULT_DAILY)
    p.add_argument("--start", default="2021-04-07")
    return p.parse_args()


def fnum(value: object, digits: int = 2) -> str:
    if value is None or value == "" or pd.isna(value):
        return "-"
    return f"{float(value):,.{digits}f}".rstrip("0").rstrip(".")


def fpct(value: object) -> str:
    if value is None or value == "" or pd.isna(value):
        return "-"
    return f"{float(value):.2f}%"


def fbool(value: object) -> str:
    return "true" if bool(value) else "false"


def safe_float(value: object) -> float:
    if value is None or value == "" or pd.isna(value):
        return 0.0
    return float(value)


def strong_flags(row: pd.Series) -> list[str]:
    flags: list[str] = []
    checks = [
        ("20日高値更新", bool(row["break20"])),
        ("60日高値更新", bool(row["break60"])),
        ("年初来高値更新", bool(row["break_ytd"])),
        ("5日+10%以上", safe_float(row["ret5_pct"]) >= 10),
        ("10日+15%以上", safe_float(row["ret10_pct"]) >= 15),
        ("20日+20%以上", safe_float(row["ret20_pct"]) >= 20),
        ("TOPIX比20日+10%以上", safe_float(row["rel20_pct"]) >= 10),
        ("TOPIX比60日+20%以上", safe_float(row["rel60_pct"]) >= 20),
        ("出来高1.5倍以上", safe_float(row["volume_ratio"]) >= 1.5),
        ("売買代金1.5倍以上", safe_float(row["value_ratio"]) >= 1.5),
    ]
    for label, ok in checks:
        if ok:
            flags.append(label)
    return flags


def realistic_10k_lot(row: pd.Series) -> bool:
    shares = int(row["shares_for_10k_loss"])
    close = float(row["close"])
    return shares >= 1 and shares * close <= 1_000_000


def recommended_lot(row: pd.Series) -> str:
    shares = int(row["shares_for_10k_loss"])
    loss100 = float(row["hundred_loss_8pct"])
    close = float(row["close"])
    if loss100 <= 20_000:
        return "100株可"
    if shares >= 1 and shares * close <= 1_000_000:
        return f"最大損失1万円方式: {shares}株"
    return "単元未満株/見送り"


def recommended_exit_rule(action: str, row: pd.Series) -> str:
    if action == "buy_candidate":
        return "出口D:25日線割れ/最大40日"
    if action == "wait_pullback":
        return "押し目発生後に出口AまたはD"
    if bool(row["break_pullback"]):
        return "出口BまたはD"
    return "監視のみ"


def is_pullback_watch(row: pd.Series, flags_count: int) -> bool:
    near_ma = bool(row.get("near_ma25", False)) or bool(row.get("near_ma10", False))
    return (
        bool(row["break_pullback"])
        and safe_float(row["rel20_pct"]) > 0
        and near_ma
        and bool(row.get("volume_contract", False))
        and flags_count <= 1
    )


def classify(row: pd.Series, trend_score: int, danger_count: int, liquid_ok: bool, st_flags: list[str]) -> tuple[str, str, str]:
    strong_score = len(st_flags)
    high_break = bool(row["break20"]) or bool(row["break60"]) or bool(row["break_ytd"])
    overheat = bool(row["danger_today_plus10"]) or bool(row["danger_5d_plus25"]) or safe_float(row["ret5_pct"]) >= 25
    bad_candle = bool(row["danger_long_upper"]) or bool(row["danger_low_close"]) or bool(row["danger_gap_bear"])
    high_price_risk = bool(row["danger_high_price"]) or bool(row["danger_hundred_loss_over20k"])
    can_10k = realistic_10k_lot(row)

    if trend_score >= 85 and danger_count <= 1 and liquid_ok and can_10k:
        return "buy_candidate", "score>=85、警戒1以下、流動性OK、最大損失1万円方式で買える", "実弾候補"

    if is_pullback_watch(row, danger_count):
        return "monitor", "初押し条件、TOPIX比20日プラス、10/25日線付近、出来高減少", "押し目監視候補"

    if danger_count >= 2 or not liquid_ok or bad_candle:
        reasons = []
        if danger_count >= 2:
            reasons.append("警戒フラグ2個以上")
        if high_price_risk:
            reasons.append("値嵩/100株リスク過大")
        if overheat:
            reasons.append("短期過熱")
        if bad_candle:
            reasons.append("弱い足型")
        if not liquid_ok:
            reasons.append("流動性不足")
        category = "強いけど買えない候補" if strong_score >= 2 or safe_float(row["rel20_pct"]) >= 10 else "高値掴み警戒"
        return "avoid", "、".join(reasons) or "追わない", category

    if high_break and overheat and not bool(row["break_pullback"]):
        return "wait_pullback", "高値更新直後で短期過熱、まだ押し目ではない", "押し目待ち"

    if trend_score >= 80:
        return "monitor", "score>=80、実弾条件未達", "監視候補"

    if strong_score >= 2:
        reason = f"強トレンド条件{strong_score}個: " + "、".join(st_flags[:5])
        if high_price_risk:
            reason += "、100株リスク大"
        return "monitor", reason, "強トレンド候補"

    return "", "抽出対象外", ""


def build_latest_frame(daily_by_code: dict[str, pd.DataFrame]) -> tuple[pd.Timestamp, pd.DataFrame]:
    latest_date = max(pd.Timestamp(g["date"].max()).normalize() for g in daily_by_code.values() if not g.empty)
    rows: list[dict[str, object]] = []
    for code, g in daily_by_code.items():
        today = g[g["date"].dt.normalize().eq(latest_date)]
        if today.empty:
            continue
        row = today.iloc[-1]
        score = score_row(row)
        flags = danger_flags(row)
        st_flags = strong_flags(row)
        liquid_ok = not bool(row["danger_low_value"])
        action, reason, category = classify(row, int(score["trend_score"]), len(flags), liquid_ok, st_flags)
        rows.append(
            {
                "code": str(code),
                "name": row["name"],
                "close": round(float(row["close"]), 4),
                "trend_score": int(score["trend_score"]),
                "break20": bool(row["break20"]),
                "break60": bool(row["break60"]),
                "break_ytd": bool(row["break_ytd"]),
                "break_pullback": bool(row["break_pullback"]),
                "volume_ratio": round(safe_float(row["volume_ratio"]), 4),
                "value_ratio": round(safe_float(row["value_ratio"]), 4),
                "rel20_pct": round(safe_float(row["rel20_pct"]), 4),
                "rel60_pct": round(safe_float(row["rel60_pct"]), 4),
                "ret5_pct": round(safe_float(row["ret5_pct"]), 4),
                "ret10_pct": round(safe_float(row["ret10_pct"]), 4),
                "ret20_pct": round(safe_float(row["ret20_pct"]), 4),
                "danger_flags": ";".join(flags),
                "danger_flags_count": len(flags),
                "hundred_amount": round(float(row["hundred_amount"]), 2),
                "hundred_loss_8pct": round(float(row["hundred_loss_8pct"]), 2),
                "shares_for_10k_loss": int(row["shares_for_10k_loss"]),
                "strong_trend_score": len(st_flags),
                "strong_trend_flags": ";".join(st_flags),
                "liquid_ok": liquid_ok,
                "action": action,
                "reason": reason,
                "category": category,
            }
        )
    df = pd.DataFrame(rows)
    df = df.sort_values(["trend_score", "rel20_pct", "value_ratio", "volume_ratio", "ret20_pct"], ascending=[False, False, False, False, False]).reset_index(drop=True)
    df["rank"] = range(1, len(df) + 1)
    df["recommended_lot"] = df.apply(lambda r: recommended_lot(r), axis=1)
    df["recommended_exit_rule"] = df.apply(lambda r: recommended_exit_rule(str(r["action"]), r), axis=1)
    return latest_date, df


def extracted(df: pd.DataFrame) -> pd.DataFrame:
    mask = (
        df["action"].isin(["buy_candidate", "monitor", "wait_pullback", "avoid"])
        & (
            df["trend_score"].ge(80)
            | df["strong_trend_score"].ge(2)
            | df["break_pullback"]
            | df["category"].isin(["強いけど買えない候補", "押し目監視候補", "押し目待ち"])
        )
    )
    return df[mask].copy()


def table_for(df: pd.DataFrame, limit: int = DISPLAY_LIMIT) -> str:
    headers = [
        "code",
        "name",
        "close",
        "score",
        "rank",
        "action",
        "reason",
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
        "100株額",
        "100株-8%",
        "10k株数",
        "lot",
        "exit",
    ]
    rows = []
    for r in df.head(limit).itertuples(index=False):
        rows.append(
            [
                r.code,
                r.name,
                fnum(r.close),
                r.trend_score,
                r.rank,
                r.action or "-",
                r.reason,
                fbool(r.break20),
                fbool(r.break60),
                fbool(r.break_ytd),
                fbool(r.break_pullback),
                fnum(r.volume_ratio),
                fnum(r.value_ratio),
                fpct(r.rel20_pct),
                fpct(r.rel60_pct),
                fpct(r.ret5_pct),
                fpct(r.ret10_pct),
                fpct(r.ret20_pct),
                r.danger_flags or "-",
                r.danger_flags_count,
                fnum(r.hundred_amount),
                fnum(r.hundred_loss_8pct),
                r.shares_for_10k_loss,
                r.recommended_lot,
                r.recommended_exit_rule,
            ]
        )
    return md_table(headers, rows)


def tv_code(code: str) -> str:
    return f"TSE:{code}"


def write_outputs(latest_date: pd.Timestamp, df_all: pd.DataFrame) -> tuple[Path, Path, Path]:
    date_s = latest_date.date().isoformat()
    md_path = OUT_DIR / f"today_strong_trend_stocks_{date_s}.md"
    csv_path = OUT_DIR / f"today_strong_trend_stocks_{date_s}.csv"
    watch_path = OUT_DIR / f"today_trend_watchlist_{date_s}.txt"
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    df = extracted(df_all)
    df[OUTPUT_COLUMNS].to_csv(csv_path, index=False, encoding="utf-8-sig")

    buy = df[(df["trend_score"] >= 85) & (df["danger_flags_count"] <= 1) & df["liquid_ok"] & df.apply(realistic_10k_lot, axis=1)]
    monitor = df[(df["action"].eq("monitor")) & (df["category"].isin(["監視候補", "強トレンド候補"]))]
    pullback = df[(df["category"].isin(["押し目監視候補", "押し目待ち"])) | df["break_pullback"]]
    unbuyable = df[df["category"].eq("強いけど買えない候補")]
    ranking = df_all.sort_values(["trend_score", "rel20_pct", "value_ratio", "volume_ratio", "ret20_pct"], ascending=[False, False, False, False, False]).head(20)
    sns_no_chase = df[(df["strong_trend_score"] >= 4) & (df["danger_flags_count"] >= 2)].sort_values(["strong_trend_score", "rel20_pct"], ascending=[False, False])
    watch = df[df["action"].isin(["monitor", "wait_pullback"])].sort_values(["strong_trend_score", "trend_score", "rel20_pct"], ascending=[False, False, False])
    if len(watch) < 30:
        watch = pd.concat([watch, unbuyable.head(30 - len(watch))], ignore_index=True).drop_duplicates("code")
    watch_codes = [tv_code(str(c)) for c in watch["code"].head(50)]
    watch_path.write_text("\n".join(watch_codes) + ("\n" if watch_codes else ""), encoding="utf-8")

    conclusion = "新規買いなし" if buy.empty else "最大損失1万円方式で実弾候補あり"
    md_path.write_text(
        "\n".join(
            [
                f"# 今日の強トレンド銘柄 {date_s}",
                "",
                "## 1. 今日の結論",
                f"- 実弾候補: {'あり' if len(buy) else 'なし'}",
                f"- 買ってよい銘柄数: {len(buy)}",
                f"- 監視候補数: {len(monitor)}",
                f"- 押し目待ち数: {len(pullback)}",
                f"- 高値掴み警戒数: {len(unbuyable)}",
                f"- 今日の方針: {conclusion}。monitor は監視のみ、wait_pullback は押し目待ち、avoid は買わない。",
                "",
                "## 2. 実弾候補",
                "本日の実弾候補なし" if buy.empty else table_for(buy),
                "",
                "## 3. 監視候補",
                table_for(monitor),
                "",
                "## 4. 押し目監視候補",
                table_for(pullback),
                "",
                "## 5. 強いけど買えない候補",
                table_for(unbuyable),
                "",
                "## 6. 今日の上位トレンド銘柄ランキング",
                table_for(ranking, limit=20),
                "",
                "## 7. SNSで話題になっても飛びつかない銘柄",
                table_for(sns_no_chase),
                "",
                "## 8. 明日以降の監視リスト",
                "```text",
                "\n".join(watch_codes),
                "```",
                "",
                "## 9. 今日の売買判断",
                "- buy_candidate がある場合: 最大損失1万円方式で候補",
                "- buy_candidate がない場合: 新規買いなし",
                "- monitor は監視のみ",
                "- wait_pullback は押し目待ち",
                "- avoid は買わない",
                f"- 本日の判断: {conclusion}",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    return md_path, csv_path, watch_path


def main() -> None:
    args = parse_args()
    daily = load_daily(args.daily, args.start)
    latest_date, df = build_latest_frame(daily)
    md_path, csv_path, watch_path = write_outputs(latest_date, df)
    print(f"latest_date: {latest_date.date().isoformat()}")
    print(f"rows: {len(df)}")
    print(f"markdown: {md_path}")
    print(f"csv: {csv_path}")
    print(f"watchlist: {watch_path}")


if __name__ == "__main__":
    main()
