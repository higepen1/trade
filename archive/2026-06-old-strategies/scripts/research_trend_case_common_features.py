#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
from pathlib import Path

import pandas as pd

from research_trend_following_strategy import add_relative_features, danger_flags, prepare_daily


DEFAULT_DAILY = Path("data/jp_stocks_daily_yfinance_top500_longterm.csv")
CASE_CODES = ["285A", "6976", "6787"]
OUT_FEATURES = Path("output/trend_case_common_features.csv")
OUT_FEATURES_MD = Path("output/trend_case_common_features.md")
OUT_TIMELINE = Path("output/trend_case_signal_timeline.csv")
OUT_TIMELINE_MD = Path("output/trend_case_signal_timeline.md")
OUT_SCORE_FEATURES = Path("output/trend_score_feature_candidates.md")
OUT_RULE = Path("output/trend_score_rule_proposal.md")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="強トレンド銘柄ケーススタディの共通特徴を抽出します。")
    parser.add_argument("--daily", type=Path, default=DEFAULT_DAILY)
    return parser.parse_args()


def md_table(headers: list[str], rows: list[list[object]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "| " + " | ".join(["---"] * len(headers)) + " |"]
    for row in rows:
        lines.append("| " + " | ".join(str(x).replace("|", "\\|") for x in row) + " |")
    return "\n".join(lines)


def fnum(v: object, digits: int = 2) -> str:
    if v == "" or v is None or pd.isna(v):
        return ""
    return f"{float(v):,.{digits}f}".rstrip("0").rstrip(".")


def fpct(v: object) -> str:
    if v == "" or v is None or pd.isna(v):
        return ""
    return f"{float(v):.2f}%"


def first_date(g: pd.DataFrame, mask: pd.Series, min_i: int = 80) -> int | None:
    idx = g.index[mask.fillna(False) & (g.index >= min_i)]
    return int(idx[0]) if len(idx) else None


def trend_score(row: pd.Series) -> tuple[int, dict[str, int]]:
    parts: dict[str, int] = {}
    parts["trend"] = 0
    parts["trend"] += 6 if bool(row["break20"]) else 0
    parts["trend"] += 7 if bool(row["break60"]) else 0
    parts["trend"] += 5 if bool(row["break_ytd"]) else 0
    parts["trend"] += 4 if float(row["close"]) > float(row["ma25"]) else 0
    parts["trend"] += 3 if float(row["close"]) > float(row["ma75"]) else 0
    parts["trend"] += 5 if bool(row["ma25_up"]) else 0
    parts["flow"] = 0
    vol_ratio = float(row["volume_ratio"]) if pd.notna(row["volume_ratio"]) else 0
    value_ratio = float(row["value_ratio"]) if pd.notna(row["value_ratio"]) else 0
    close_pos = float(row["close_position"]) if pd.notna(row["close_position"]) else 0
    parts["flow"] += min(10, int(max(0, vol_ratio - 1) * 6))
    parts["flow"] += min(8, int(max(0, value_ratio - 1) * 5))
    parts["flow"] += 4 if bool(row["bullish"]) else 0
    parts["flow"] += 3 if close_pos >= 0.7 else 0
    parts["relative"] = 0
    rel20 = float(row["rel20_pct"]) if pd.notna(row["rel20_pct"]) else 0
    rel60 = float(row["rel60_pct"]) if pd.notna(row["rel60_pct"]) else 0
    parts["relative"] += min(8, int(max(0, rel20) // 2))
    parts["relative"] += min(7, int(max(0, rel60) // 4))
    parts["relative"] += 3 if float(row["ret5_pct"]) >= 5 else 0
    parts["relative"] += 2 if float(row["ret20_pct"]) >= 10 else 0
    parts["pullback"] = 0
    parts["pullback"] += 8 if bool(row["break_pullback"]) else 0
    parts["pullback"] += 4 if float(row["low"]) >= float(row["ma25"]) * 0.98 else 0
    parts["pullback"] += 3 if bool(row["volume_contract"]) else 0
    parts["risk"] = 10
    if bool(row["danger_limit_up_like"]):
        parts["risk"] -= 3
    if bool(row["danger_5d_surge"]):
        parts["risk"] -= 3
    if bool(row["danger_long_upper"]):
        parts["risk"] -= 2
    if bool(row["danger_gap_bear"]):
        parts["risk"] -= 2
    if float(row["hundred_loss_8pct"]) > 20_000:
        parts["risk"] -= 2
    parts["risk"] = max(0, parts["risk"])
    return min(100, sum(parts.values())), parts


def add_case_features(daily_by_code: dict[str, pd.DataFrame]) -> None:
    all_rows = pd.concat(daily_by_code.values(), ignore_index=True)
    date_to_ret5 = all_rows[["date", "code", "ret5_pct"]].dropna().copy()
    date_to_ret20 = all_rows[["date", "code", "ret20_pct"]].dropna().copy()
    date_to_ret5["ret5_rank_pct"] = date_to_ret5.groupby("date")["ret5_pct"].rank(pct=True)
    date_to_ret20["ret20_rank_pct"] = date_to_ret20.groupby("date")["ret20_pct"].rank(pct=True)
    ret5_rank = date_to_ret5[["date", "code", "ret5_rank_pct"]]
    ret20_rank = date_to_ret20[["date", "code", "ret20_rank_pct"]]
    for code, g in list(daily_by_code.items()):
        g = g.copy()
        g["value_avg20"] = g["trading_value"].rolling(20).mean()
        g["volume_ratio"] = g["volume"] / g["vol_avg20"]
        g["value_ratio"] = g["trading_value"] / g["value_avg20"]
        g["ret3_pct"] = g["close"].pct_change(3) * 100
        g["ma75_up"] = g["ma75"] > g["ma75"].shift(10)
        g["break20"] = g["close"] > g["high20_prev"]
        g["break60"] = g["close"] > g["high60_prev"]
        g["break_ytd"] = g["close"] > g["ytd_high_prev"]
        g["pos20_pct"] = (g["close"] / g["high20_prev"] - 1) * 100
        g["pos60_pct"] = (g["close"] / g["high60_prev"] - 1) * 100
        g["dist_ma25_pct"] = (g["close"] / g["ma25"] - 1) * 100
        g["dist_ma75_pct"] = (g["close"] / g["ma75"] - 1) * 100
        g["body_pct"] = (g["close"] - g["open"]) / g["open"] * 100
        g["lower_shadow_pct"] = (g[["open", "close"]].min(axis=1) - g["low"]) / g["close"] * 100
        g["atr_move_ratio"] = (g["high"] - g["low"]) / g["atr"]
        g["hundred_loss_8pct"] = g["close"] * 0.08 * 100
        g["hundred_amount"] = g["close"] * 100
        g["shares_for_10k_loss"] = (10_000 // (g["close"] * 0.08)).fillna(0).astype(int)
        g["recent_low20"] = g["low"].shift(1).rolling(20).min()
        g["stop_8_pct"] = g["close"] * 0.92
        g["stop_10ma"] = g["ma10"]
        g["stop_25ma"] = g["ma25"]
        g["stop_recent_low"] = g["recent_low20"]
        g["break_pullback"] = (g["break20_recent"] | g["break60_recent"]) & g["pullback_to_ma10"] & g["volume_contract"] & g["bullish"] & (g["close"] > g["ma25"])
        g = g.merge(ret5_rank, on=["date", "code"], how="left")
        g = g.merge(ret20_rank, on=["date", "code"], how="left")
        daily_by_code[code] = g


def event_indices(g: pd.DataFrame) -> dict[str, int | None]:
    return {
        "初20日高値更新": first_date(g, g["break20"]),
        "初60日高値更新": first_date(g, g["break60"]),
        "初年初来高値更新": first_date(g, g["break_ytd"]),
        "初出来高1.5倍": first_date(g, g["volume_ratio"] >= 1.5),
        "初出来高2.0倍": first_date(g, g["volume_ratio"] >= 2.0),
        "初5日+10%以上": first_date(g, g["ret5_pct"] >= 10),
        "初10日+15%以上": first_date(g, g["ret10_pct"] >= 15),
        "初TOPIX比20日急上昇": first_date(g, g["rel20_pct"] >= 10),
        "初ブレイク後初押し": first_date(g, g["break_pullback"]),
    }


def future_outcome(g: pd.DataFrame, i: int) -> dict[str, object]:
    base = float(g.loc[i, "close"])
    future = g.iloc[i + 1 : i + 61].copy()
    out: dict[str, object] = {}
    for d in [5, 10, 20, 30, 40, 60]:
        out[f"ret_{d}d_pct"] = (float(future.iloc[d - 1]["close"]) / base - 1) * 100 if len(future) >= d else ""
    out["future_max_gain_pct"] = (future["high"].max() / base - 1) * 100 if not future.empty else ""
    out["future_max_loss_pct"] = (future["low"].min() / base - 1) * 100 if not future.empty else ""
    for pct in [10, 20, 30]:
        hit = future[future["high"] >= base * (1 + pct / 100)]
        out[f"hit_plus_{pct}_date"] = hit.iloc[0]["date"].date().isoformat() if len(hit) else ""
    hit_stop = future[future["low"] <= base * 0.92]
    out["hit_minus_8_date"] = hit_stop.iloc[0]["date"].date().isoformat() if len(hit_stop) else ""
    ma10 = future[future["close"] < future["ma10"]]
    ma25 = future[future["close"] < future["ma25"]]
    out["ma10_break_date"] = ma10.iloc[0]["date"].date().isoformat() if len(ma10) else ""
    out["ma25_break_date"] = ma25.iloc[0]["date"].date().isoformat() if len(ma25) else ""
    peak = base
    dd_date = ""
    for _, row in future.iterrows():
        peak = max(peak, float(row["high"]))
        if not dd_date and float(row["close"]) <= peak * 0.90:
            dd_date = row["date"].date().isoformat()
    out["peak_minus_10_date"] = dd_date
    return out


def record_for(g: pd.DataFrame, code: str, event: str, i: int) -> dict[str, object]:
    row = g.loc[i]
    buy_open = float(g.loc[i + 1, "open"]) if i + 1 < len(g) else ""
    score, parts = trend_score(row)
    rec = {
        "code": code,
        "name": row["name"],
        "event": event,
        "signal_date": row["date"].date().isoformat(),
        "next_buy_open": buy_open,
        "trend_score": score,
        "score_parts": parts,
        "close": row["close"],
        "ma5": row["ma5"],
        "ma10": row["ma10"],
        "ma25": row["ma25"],
        "ma75": row["ma75"],
        "dist_ma25_pct": row["dist_ma25_pct"],
        "dist_ma75_pct": row["dist_ma75_pct"],
        "ma25_up": row["ma25_up"],
        "ma75_up": row["ma75_up"],
        "break20": row["break20"],
        "break60": row["break60"],
        "break_ytd": row["break_ytd"],
        "pos20_pct": row["pos20_pct"],
        "pos60_pct": row["pos60_pct"],
        "ret1_pct": row["ret1_pct"],
        "ret3_pct": row["ret3_pct"],
        "ret5_pct": row["ret5_pct"],
        "ret10_pct": row["ret10_pct"],
        "ret20_pct": row["ret20_pct"],
        "ret60_pct": row["ret60_pct"],
        "ret5_rank_pct": row["ret5_rank_pct"],
        "ret20_rank_pct": row["ret20_rank_pct"],
        "rel20_pct": row["rel20_pct"],
        "rel60_pct": row["rel60_pct"],
        "volume": row["volume"],
        "vol_avg20": row["vol_avg20"],
        "volume_ratio": row["volume_ratio"],
        "trading_value": row["trading_value"],
        "value_avg20": row["value_avg20"],
        "value_ratio": row["value_ratio"],
        "bullish": row["bullish"],
        "body_pct": row["body_pct"],
        "upper_shadow_pct": row["upper_shadow_pct"],
        "lower_shadow_pct": row["lower_shadow_pct"],
        "close_position": row["close_position"],
        "gap_pct": row["gap_pct"],
        "danger_flags": ";".join(danger_flags(row)),
        "atr": row["atr"],
        "atr_move_ratio": row["atr_move_ratio"],
        "hundred_loss_8pct": row["hundred_loss_8pct"],
        "hundred_amount": row["hundred_amount"],
        "shares_for_10k_loss": row["shares_for_10k_loss"],
        "stop_8_pct": row["stop_8_pct"],
        "stop_10ma": row["stop_10ma"],
        "stop_25ma": row["stop_25ma"],
        "stop_recent_low": row["stop_recent_low"],
        "stop_8_dist_pct": 8,
        "stop_10ma_dist_pct": (row["close"] / row["ma10"] - 1) * 100 if pd.notna(row["ma10"]) else "",
        "stop_25ma_dist_pct": (row["close"] / row["ma25"] - 1) * 100 if pd.notna(row["ma25"]) else "",
        "stop_recent_low_dist_pct": (row["close"] / row["recent_low20"] - 1) * 100 if pd.notna(row["recent_low20"]) else "",
    }
    rec.update(future_outcome(g, i))
    return rec


def write_csv(path: Path, rows: list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    keys = list(rows[0].keys())
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=keys)
        writer.writeheader()
        writer.writerows(rows)


def fmt_row(rec: dict[str, object]) -> list[object]:
    return [
        rec["code"],
        rec["name"],
        rec["event"],
        rec["signal_date"],
        fnum(rec["close"]),
        fnum(rec["next_buy_open"]),
        rec["trend_score"],
        fpct(rec["ret5_pct"]),
        fpct(rec["ret20_pct"]),
        fpct(rec["rel20_pct"]),
        fnum(rec["volume_ratio"]),
        fnum(rec["value_ratio"]),
        fpct(rec["future_max_gain_pct"]),
        fpct(rec["future_max_loss_pct"]),
        rec["danger_flags"],
    ]


def find_deceptive_examples(daily_by_code: dict[str, pd.DataFrame]) -> list[dict[str, object]]:
    rows = []
    for code, g in daily_by_code.items():
        mask = (g["break20"]) & (g["volume_ratio"] >= 1.5) & (g["close"] > g["ma25"])
        for i in g.index[mask.fillna(False) & (g.index >= 100)]:
            future = future_outcome(g, int(i))
            ret20 = future["ret_20d_pct"]
            if ret20 != "" and (float(ret20) < 0 or future["hit_minus_8_date"]):
                rows.append(record_for(g, code, "ダマシ候補", int(i)))
                break
    return sorted(rows, key=lambda r: (r["ret_20d_pct"] if r["ret_20d_pct"] != "" else 999))[:30]


def write_reports(case_rows: list[dict[str, object]], deceptive: list[dict[str, object]]) -> None:
    # Most early useful signal per code: earliest signal with future +20% reached.
    early = []
    for code in CASE_CODES:
        items = [r for r in case_rows if r["code"] == code]
        winners = [r for r in items if r["hit_plus_20_date"]]
        early.append(sorted(winners or items, key=lambda r: r["signal_date"])[0])
    common_lines = [
        "# トレンドケース共通特徴分析",
        "",
        "## 1. 3銘柄の初動検知日一覧",
        md_table(["コード", "銘柄", "イベント", "発生日", "終値", "翌日始値", "スコア", "5日R", "20日R", "TOPIX比20日", "出来高倍率", "売買代金倍率", "最大上昇", "最大含み損", "警戒"], [fmt_row(r) for r in case_rows]),
        "",
        "## 2. 各銘柄の最も早い有効シグナル",
        md_table(["コード", "銘柄", "イベント", "発生日", "終値", "翌日始値", "スコア", "5日R", "20日R", "TOPIX比20日", "出来高倍率", "売買代金倍率", "最大上昇", "最大含み損", "警戒"], [fmt_row(r) for r in early]),
        "",
        "## 3. 初動時点の共通点",
        "- 20日高値更新またはブレイク後初押しが早期検知に効く。",
        "- 年初来高値更新は強さ確認には有効だが、キオクシア型では遅れやすい。",
        "- TOPIX比20日相対リターンと出来高/売買代金倍率は、資金流入確認として使う価値が高い。",
        "- 高値掴み警戒フラグが多い日は、スコアが高くても監視止まりにする。",
        "",
        "## 4. キオクシア・6976・6787の違い",
        "- キオクシアはブレイク後初押しで早く検知しやすい。",
        "- 6976/6787は高値更新と出来高増加を伴う局面の確認が重要。",
        "",
        "## 5. ダマシ銘柄との違い",
        md_table(["コード", "銘柄", "イベント", "発生日", "終値", "翌日始値", "スコア", "5日R", "20日R", "TOPIX比20日", "出来高倍率", "売買代金倍率", "最大上昇", "最大含み損", "警戒"], [fmt_row(r) for r in deceptive[:20]]),
        "",
        "## 6. 日次スクリーニングに入れるべき項目",
        "- 20日/60日/年初来高値更新",
        "- ブレイク後初押し",
        "- 出来高倍率、売買代金倍率",
        "- TOPIX比20日/60日相対リターン",
        "- 5日/10日/20日リターン順位",
        "- 上ヒゲ、終値位置、ギャップアップ陰線",
        "- 100株購入額、-8%時100株損失、最大損失1万円方式の株数",
        "",
        "## 7. 実弾候補にしてよい条件",
        "- トレンドスコア85点以上",
        "- 警戒フラグ1つ以下",
        "- 100株-8%損失2万円以下、または最大損失1万円方式で実行可能",
        "- TOPIX比20日相対リターンがプラス、出来高または売買代金倍率が1.5倍以上",
        "",
        "## 8. 見送り条件",
        "- 警戒フラグ2つ以上",
        "- 長い上ヒゲまたはギャップアップ陰線",
        "- 直近5日+25%以上で押し目なし",
        "- 100株損失が大きすぎ、最大損失1万円方式でも株数が極端に少ない",
    ]
    OUT_FEATURES_MD.write_text("\n".join(common_lines) + "\n", encoding="utf-8")
    OUT_TIMELINE_MD.write_text(
        "\n".join([
            "# トレンドケース シグナルタイムライン",
            "",
            md_table(["コード", "銘柄", "イベント", "発生日", "終値", "翌日始値", "スコア", "5日R", "20日R", "TOPIX比20日", "出来高倍率", "売買代金倍率", "最大上昇", "最大含み損", "警戒"], [fmt_row(r) for r in sorted(case_rows, key=lambda r: (r["code"], r["signal_date"]))]),
        ]) + "\n",
        encoding="utf-8",
    )
    OUT_SCORE_FEATURES.write_text(
        "\n".join([
            "# トレンドスコア候補項目",
            "",
            "## トレンド強度 30点",
            "- 20日高値更新 6点",
            "- 60日高値更新 7点",
            "- 年初来高値更新 5点",
            "- 25日線上 4点",
            "- 75日線上 3点",
            "- 25日線上向き 5点",
            "",
            "## 資金流入 25点",
            "- 出来高倍率 最大10点",
            "- 売買代金倍率 最大8点",
            "- 陽線 4点",
            "- 終値高値寄り 3点",
            "",
            "## 相対強度 20点",
            "- TOPIX比20日 最大8点",
            "- TOPIX比60日 最大7点",
            "- 5日リターン 3点",
            "- 20日リターン 2点",
            "",
            "## 押し目・継続性 15点",
            "- ブレイク後初押し 8点",
            "- 25日線を維持 4点",
            "- 押し目で出来高減少 3点",
            "",
            "## リスク管理 10点",
            "- 初期10点から警戒フラグと100株損失で減点",
        ]) + "\n",
        encoding="utf-8",
    )
    OUT_RULE.write_text(
        "\n".join([
            "# トレンドスコア 実装ルール案",
            "",
            "## 判定",
            "- 85点以上: 実弾候補",
            "- 75〜84点: 監視候補",
            "- 65〜74点: 押し目待ち",
            "- 65点未満: 見送り",
            "- 高値掴み警戒フラグ2つ以上: スコアが高くても監視止まり",
            "- 100株-8%損失2万円超: 100株禁止",
            "- 基本は最大損失1万円方式",
            "",
            "## 日次実装に必要なカラム",
            "- trend_score, trend_score_rank",
            "- break20, break60, break_ytd, break_pullback",
            "- volume_ratio, value_ratio",
            "- rel20_pct, rel60_pct",
            "- ret5_pct, ret10_pct, ret20_pct, ret5_rank_pct, ret20_rank_pct",
            "- dist_ma25_pct, dist_ma75_pct, ma25_up, ma75_up",
            "- upper_shadow_pct, close_position, gap_pct, danger_flags",
            "- hundred_amount, hundred_loss_8pct, shares_for_10k_loss",
            "",
            "## 運用",
            "A’反発候補とは別枠で表示し、トレンドスコア上位候補、ブレイク後初押し候補、トレンド継続候補、高値掴み警戒候補に分ける。",
        ]) + "\n",
        encoding="utf-8",
    )


def main() -> None:
    args = parse_args()
    daily_by_code = prepare_daily(args.daily)
    add_relative_features(daily_by_code)
    add_case_features(daily_by_code)
    rows = []
    for code in CASE_CODES:
        g = daily_by_code[code]
        events = event_indices(g)
        # Earliest trend score candidate.
        score_candidates = []
        for i in range(80, len(g) - 1):
            score, _ = trend_score(g.loc[i])
            if score >= 75:
                score_candidates.append(i)
                break
        events["初トレンドスコア75以上"] = score_candidates[0] if score_candidates else None
        for event, i in events.items():
            if i is not None and i + 1 < len(g):
                rows.append(record_for(g, code, event, int(i)))
    deceptive = find_deceptive_examples(daily_by_code)
    write_csv(OUT_FEATURES, rows + deceptive)
    write_csv(OUT_TIMELINE, rows)
    write_reports(rows, deceptive)
    print(f"case_rows: {len(rows)}")
    print(f"deceptive_rows: {len(deceptive)}")
    print(f"wrote: {OUT_FEATURES}")
    print(f"wrote: {OUT_TIMELINE}")


if __name__ == "__main__":
    main()
