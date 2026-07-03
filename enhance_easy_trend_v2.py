#!/usr/bin/env python3
from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

from easy_trend_lib import (
    CASE_STUDY_CODES,
    DEFAULT_DAILY,
    OUT_DIR,
    V2_REPORT_COLUMNS,
    add_features,
    add_v2_filter_columns,
    apply_sizing,
    apply_v2_filters,
    build_scored_frame,
    instrument_type,
    load_daily,
    md_table,
    num,
    pct,
    simulate_exit,
    summarize_trades,
    yen,
)


LOSS_TARGET_CODES = ["6525", "4011", "1459", "4575", "2170", "4046", "6238", "6327"]
SIZING_METHODS = ["最大損失5,000円", "最大損失1万円"]
EXIT_RULES = ["Exit A", "Exit C", "Exit D"]
STAGES = [
    ("current", "現行ルール"),
    ("inverse", "インバース除外"),
    ("leveraged_split", "インバース除外＋レバETF別枠"),
    ("overheat", "さらに急騰過熱除外"),
    ("candle", "さらに足型danger強化"),
    ("etf_split", "さらにETF/個別分離"),
]


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Easy Trend Bot v2 フィルタ検証と日次レポートを生成します。")
    p.add_argument("--daily", type=Path, default=DEFAULT_DAILY)
    p.add_argument("--start", default="2021-06-01")
    return p.parse_args()


def rough_candidates(features: pd.DataFrame) -> pd.DataFrame:
    return features[
        (features["value_avg20"] >= 50_000_000)
        & (features["ma75"].notna())
        & (
            features["break20"].fillna(False)
            | features["break60"].fillna(False)
            | features["break_ytd"].fillna(False)
            | (features["ret20"] >= 10)
            | (features["ret60"] >= 18)
            | (features["rel20"] >= 8)
            | (features["code"].isin(CASE_STUDY_CODES + LOSS_TARGET_CODES))
        )
    ].copy()


def build_signals(scored: pd.DataFrame, stage: str) -> pd.DataFrame:
    if stage == "current":
        x = scored[
            scored["action"].isin(["buy_candidate", "strong_watch"])
            & (scored["easy_trend_score"] >= 70)
            & (scored["value_avg20"] >= 50_000_000)
            & (~scored["bad_price_adjustment"].fillna(False))
        ].copy()
    else:
        filtered = apply_v2_filters(scored, stage)
        x = filtered[
            filtered["v2_action"].isin(["buy_candidate", "strong_watch"])
            & (filtered["easy_trend_score"] >= 70)
            & (filtered["value_avg20"] >= 50_000_000)
            & (~filtered["bad_price_adjustment"].fillna(False))
        ].copy()
    x = x.sort_values(["date", "easy_trend_score", "trend_strength", "money_flow_score"], ascending=[True, False, False, False])
    return x.groupby("date", as_index=False).head(1).reset_index(drop=True)


def trades_for(by_code: dict[str, pd.DataFrame], signals: pd.DataFrame, exit_rule: str) -> pd.DataFrame:
    active_until = pd.Timestamp.min
    rows = []
    for sig in signals.sort_values("date").itertuples(index=False):
        sig_date = pd.Timestamp(sig.date)
        if active_until > sig_date:
            continue
        g = by_code.get(str(sig.code))
        if g is None:
            continue
        locs = g.index[g["date"].eq(sig_date)].tolist()
        if not locs:
            continue
        trade = simulate_exit(g, locs[0], exit_rule)
        if trade is None:
            continue
        item = trade.__dict__
        item["score"] = int(sig.easy_trend_score)
        rows.append(item)
        active_until = trade.exit_date
    return pd.DataFrame(rows)


def summary_rows(features: pd.DataFrame, scored: pd.DataFrame) -> tuple[pd.DataFrame, dict[tuple[str, str], pd.DataFrame], dict[str, pd.DataFrame]]:
    all_signal_codes = set(scored["code"].astype(str))
    by_code = {
        c: g.sort_values("date").reset_index(drop=True)
        for c, g in features[features["code"].astype(str).isin(all_signal_codes)].groupby("code", sort=False)
    }
    rows = []
    trades_by_key: dict[tuple[str, str], pd.DataFrame] = {}
    signals_by_stage: dict[str, pd.DataFrame] = {}
    for stage, label in STAGES:
        signals = build_signals(scored, stage)
        signals_by_stage[stage] = signals
        for exit_rule in EXIT_RULES:
            trades = trades_for(by_code, signals, exit_rule)
            trades_by_key[(stage, exit_rule)] = trades
            for sizing in SIZING_METHODS:
                sized = apply_sizing(trades, sizing) if not trades.empty else trades.assign(pnl_yen=[])
                st = summarize_trades(sized, sizing)
                rows.append(
                    {
                        "stage": stage,
                        "stage_label": label,
                        "exit_rule": exit_rule,
                        "sizing": sizing,
                        **st,
                    }
                )
    return pd.DataFrame(rows), trades_by_key, signals_by_stage


def validation_report(stats: pd.DataFrame, trades_by_key: dict[tuple[str, str], pd.DataFrame], signals_by_stage: dict[str, pd.DataFrame], scored: pd.DataFrame) -> None:
    rows = []
    for r in stats.itertuples(index=False):
        rows.append(
            [
                r.stage_label,
                r.exit_rule,
                r.sizing,
                int(r.count),
                pct(r.avg_return_pct),
                pct(r.median_return_pct),
                pct(r.win_rate_pct),
                "inf" if r.pf == float("inf") else f"{r.pf:.2f}",
                yen(r.max_dd_yen),
                yen(r.max_loss_yen),
                int(r.max_consecutive_losses),
                pct(r.hit10_rate_pct),
                pct(r.stop8_rate_pct),
                pct(r.avg_mfe_pct),
                pct(r.avg_mae_pct),
            ]
        )
    base = stats[(stats["stage"].eq("current")) & (stats["exit_rule"].eq("Exit A")) & (stats["sizing"].eq("最大損失5,000円"))].iloc[0]
    recommended = stats[(stats["stage"].eq("overheat")) & (stats["exit_rule"].eq("Exit A")) & (stats["sizing"].eq("最大損失5,000円"))].iloc[0]
    final = stats[(stats["stage"].eq("etf_split")) & (stats["exit_rule"].eq("Exit A")) & (stats["sizing"].eq("最大損失5,000円"))].iloc[0]
    case_scored = apply_v2_filters(build_scored_frame(scored[scored["code"].isin(CASE_STUDY_CODES)].copy()), "etf_split")
    case_rows = []
    for code in CASE_STUDY_CODES:
        g = case_scored[case_scored["code"].eq(code)].sort_values("date")
        if g.empty:
            case_rows.append([code, "-", "no", "-", "-", "-"])
            continue
        first70 = g[g["easy_trend_score"] >= 70]
        first80 = g[g["easy_trend_score"] >= 80]
        latest = g.iloc[-1]
        case_rows.append(
            [
                code,
                latest["name"],
                "yes" if not first70.empty else "no",
                first80.iloc[0]["date"].date().isoformat() if not first80.empty else "-",
                int(g["easy_trend_score"].max()),
                latest["v2_action"],
            ]
        )
    year_rows = []
    final_trades = trades_by_key[("etf_split", "Exit A")]
    if not final_trades.empty:
        x = final_trades.copy()
        x["year"] = pd.to_datetime(x["entry_date"]).dt.year
        for year, g in x.groupby("year"):
            year_rows.append([year, len(g), pct(g["return_pct"].mean()), pct(g["return_pct"].median()), pct((g["return_pct"] > 0).mean() * 100), pct(g["hit_stop8"].mean() * 100)])
    md = [
        "# Easy Trend Strategy Validation v2",
        "",
        "## 新旧比較サマリ（Exit A / 最大損失5,000円）",
        md_table(
            ["項目", "現行", "売買推奨v2", "表示分離込み"],
            [
                ["件数", int(base["count"]), int(recommended["count"]), int(final["count"])],
                ["平均リターン", pct(base["avg_return_pct"]), pct(recommended["avg_return_pct"]), pct(final["avg_return_pct"])],
                ["中央値", pct(base["median_return_pct"]), pct(recommended["median_return_pct"]), pct(final["median_return_pct"])],
                ["勝率", pct(base["win_rate_pct"]), pct(recommended["win_rate_pct"]), pct(final["win_rate_pct"])],
                ["PF", f"{base['pf']:.2f}", f"{recommended['pf']:.2f}", f"{final['pf']:.2f}"],
                ["最大DD", yen(base["max_dd_yen"]), yen(recommended["max_dd_yen"]), yen(final["max_dd_yen"])],
                ["最大損失", yen(base["max_loss_yen"]), yen(recommended["max_loss_yen"]), yen(final["max_loss_yen"])],
                ["最大連敗", int(base["max_consecutive_losses"]), int(recommended["max_consecutive_losses"]), int(final["max_consecutive_losses"])],
                ["+10%到達率", pct(base["hit10_rate_pct"]), pct(recommended["hit10_rate_pct"]), pct(final["hit10_rate_pct"])],
                ["-8%到達率", pct(base["stop8_rate_pct"]), pct(recommended["stop8_rate_pct"]), pct(final["stop8_rate_pct"])],
                ["平均MFE", pct(base["avg_mfe_pct"]), pct(recommended["avg_mfe_pct"]), pct(final["avg_mfe_pct"])],
                ["平均MAE", pct(base["avg_mae_pct"]), pct(recommended["avg_mae_pct"]), pct(final["avg_mae_pct"])],
            ],
        ),
        "",
        "売買推奨v2は「インバース除外＋レバETF別枠＋急騰過熱を押し目待ち」。足型danger強化とETF/個別分離は日次表示・監視分離には使うが、現時点では売買シグナルから機械的に落としすぎるとPFが下がる。",
        "",
        "## 全比較",
        md_table(
            ["ルール", "出口", "ロット", "件数", "平均", "中央値", "勝率", "PF", "最大DD", "最大損失", "最大連敗", "+10", "-8", "平均MFE", "平均MAE"],
            rows,
        ),
        "",
        "## 年別成績（v2最終 / Exit A）",
        md_table(["年", "件数", "平均", "中央値", "勝率", "-8到達"], year_rows) if year_rows else "該当なし",
        "",
        "## 主要銘柄の検出維持",
        md_table(["code", "name", "70点以上", "初回80点日", "最高点", "最新v2分類"], case_rows),
    ]
    (OUT_DIR / "easy_trend_strategy_validation_v2.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    stats.to_csv(OUT_DIR / "easy_trend_strategy_validation_v2.csv", index=False, encoding="utf-8-sig")


def signal_feature_row(scored: pd.DataFrame, code: str) -> pd.Series | None:
    g = scored[scored["code"].eq(code)].sort_values(["easy_trend_score", "date"], ascending=[False, True])
    if g.empty:
        return None
    sigs = g[g["action"].isin(["buy_candidate", "strong_watch", "wait_pullback"])]
    return (sigs if not sigs.empty else g).iloc[0]


def loss_pattern_report(scored: pd.DataFrame, features: pd.DataFrame) -> None:
    rows = []
    scored_v2 = apply_v2_filters(scored, "etf_split")
    for code in LOSS_TARGET_CODES:
        r = signal_feature_row(scored_v2, code)
        if r is None:
            rows.append([code, "-", "データなし", "-", "-", "-", "-", "-", "-", "-", "-", "-", "-", "-", "-", "-"])
            continue
        rows.append(
            [
                code,
                r["name"],
                r["date"].date().isoformat(),
                int(r["easy_trend_score"]),
                r["v2_action"],
                pct(r["ret5"]),
                pct(r["ret20"]),
                pct(r["ma25_deviation_pct"]),
                pct(r["ma75_deviation_pct"]),
                num(r["volume_ratio"]),
                num(r["value_ratio"]),
                bool(r["upper_shadow_pct"] >= 4 and r["close_position"] <= 0.55),
                bool(r["close_position"] <= 0.30),
                bool(r["gap_pct"] >= 3 and r["close"] < r["open"]),
                bool(r["ret5"] < -8 and r["recent_break"]),
                bool(r["small_growth_high_vol_flag"] or r["value_avg20"] < 300_000_000),
                bool(r["special_watch_flag"]),
                r["v2_filter_reason"],
            ]
        )
    headers = ["code", "name", "signal", "score", "v2", "前5日R", "前20日R", "25乖離", "75乖離", "出来高倍率", "売買代金倍率", "長上ヒゲ", "終値安値", "GU陰線", "急騰後失速", "小型/低流動性", "バイオ/材料", "理由"]
    md = [
        "# Easy Trend Loss Pattern Analysis",
        "",
        "最大損失Top20で問題になりやすい銘柄群を、v2フィルタでどう扱うか確認した。",
        "",
        md_table(headers, rows),
        "",
        "## 観察",
        "- インバースETFはトレンド銘柄BOTの目的と逆なので完全除外。",
        "- バイオ/材料急騰株は値幅が出る一方で-8%到達が早いため special_watch に分離。",
        "- 25日線乖離、5日/20日急騰、長い上ヒゲ、GU陰線、売買代金急増後の弱い終値は負けやすい候補として押し目待ちまたはavoidへ寄せる。",
    ]
    (OUT_DIR / "easy_trend_loss_pattern_analysis.md").write_text("\n".join(md) + "\n", encoding="utf-8")


def future_window(features: pd.DataFrame, code: str, signal_date: pd.Timestamp, days: int = 10) -> tuple[pd.Series | None, pd.DataFrame]:
    g = features[features["code"].eq(code)].sort_values("date").reset_index(drop=True)
    locs = g.index[g["date"].eq(signal_date)].tolist()
    if not locs or locs[0] + 1 >= len(g):
        return None, pd.DataFrame()
    entry = g.iloc[locs[0] + 1]
    return entry, g.iloc[locs[0] + 1 : locs[0] + 1 + days].copy()


def win_pattern_report(trades: pd.DataFrame, scored: pd.DataFrame, features: pd.DataFrame) -> None:
    best = trades.sort_values("return_pct", ascending=False).head(20) if not trades.empty else trades
    scored_idx = scored.set_index(["code", "date"])
    rows = []
    for t in best.itertuples(index=False):
        sig_date = pd.Timestamp(t.signal_date)
        key = (str(t.code), sig_date)
        sig = scored_idx.loc[key] if key in scored_idx.index else None
        entry, fut = future_window(features, str(t.code), sig_date, 10)
        if entry is None or fut.empty or sig is None:
            continue
        entry_price = float(entry["open"])
        first5 = fut.head(5)
        rows.append(
            [
                t.code,
                t.name,
                sig_date.date().isoformat(),
                pct(t.return_pct),
                bool(first5["high"].max() >= entry_price * 1.03),
                bool(first5["high"].max() >= entry_price * 1.05),
                bool(first5["high"].max() >= entry_price * 1.10),
                bool(first5["low"].min() >= entry_price * 0.95),
                bool((fut["close"] >= fut["ma25"]).mean() >= 0.8),
                bool(sig["hold_after_break"]),
                bool(sig["value_ratio"] >= 1.5 and sig["close_position"] >= 0.55),
                sig["theme"] != "-",
                instrument_type(t.code, t.name),
            ]
        )
    md = [
        "# Easy Trend Win Pattern Analysis",
        "",
        md_table(
            ["code", "name", "signal", "return", "5日+3", "5日+5", "5日+10", "浅いMAE", "25日線維持", "高値更新維持", "出来高後維持", "テーマ本命", "種別"],
            rows,
        ),
        "",
        "## 負け銘柄との差",
        "- 勝ち取引はシグナル後5営業日以内に+3%または+5%へ進むものが多い。",
        "- 最大含み損が浅く、25日線を維持できる銘柄はExit Aと相性がよい。",
        "- テーマETFは強いテーマ確認には有効だが、本体の個別株ランキングからは分離した方が意思決定が明確になる。",
    ]
    (OUT_DIR / "easy_trend_win_pattern_analysis.md").write_text("\n".join(md) + "\n", encoding="utf-8")


def table(df: pd.DataFrame, limit: int = 30) -> str:
    rows = []
    for r in df.head(limit).itertuples(index=False):
        rows.append([r.code, r.name, int(r.easy_trend_score), r.v2_action, r.instrument_type, r.theme, num(r.close), pct(r.ret5), pct(r.ret20), pct(r.ma25_deviation_pct), num(r.value_ratio), r.v2_filter_reason, r.recommended_lot_5k])
    return md_table(["code", "name", "score", "v2", "type", "theme", "close", "ret5", "ret20", "25乖離", "value", "reason", "lot5k"], rows) if rows else "該当なし"


def daily_v2_report(scored_latest: pd.DataFrame, latest: pd.Timestamp) -> None:
    df = apply_v2_filters(scored_latest, "etf_split")
    df = df.sort_values(["easy_trend_score", "trend_strength", "money_flow_score"], ascending=False).reset_index(drop=True)
    date_s = latest.date().isoformat()
    buy = df[df["v2_action"].eq("buy_candidate")]
    strong = df[df["v2_action"].eq("strong_watch")]
    pullback = df[df["v2_action"].eq("wait_pullback")]
    lev = df[df["v2_action"].eq("leveraged_etf_watch")]
    special = df[df["v2_action"].eq("special_watch")]
    theme_etf = df[df["instrument_type"].eq("theme_etf")]
    individual = df[(df["instrument_type"].eq("individual_stock")) & (~df["v2_action"].isin(["avoid", "special_watch"]))]
    small = df[df["small_growth_high_vol_flag"]]
    watch = pd.concat([buy, strong, pullback, special], ignore_index=True).drop_duplicates("code")
    watch_codes = [f"TSE:{c}" for c in watch["code"].head(100)]
    (OUT_DIR / f"easy_trend_watchlist_v2_{date_s}.txt").write_text("\n".join(watch_codes) + ("\n" if watch_codes else ""), encoding="utf-8")
    df[V2_REPORT_COLUMNS].to_csv(OUT_DIR / f"today_easy_trend_candidates_v2_{date_s}.csv", index=False, encoding="utf-8-sig")
    md = [
        f"# 今日の簡単トレンド銘柄 v2 {date_s}",
        "",
        "※ このロット表示は旧基準(約8%/MA25/20日安値ストップ)です。実運用ではAggressive通知・Aggressiveレポートのfixed_stop_lot基準(損切り率15%/Monster20%)を使用してください。",
        "",
        "## 今日の結論",
        f"- 実弾候補: {len(buy)}",
        f"- 強監視: {len(strong)}",
        f"- 押し目待ち: {len(pullback)}",
        f"- レバETF別枠: {len(lev)}",
        f"- special_watch: {len(special)}",
        "",
        "## 実弾候補",
        table(buy, 30),
        "",
        "## 個別株ランキング Top20",
        table(individual, 20),
        "",
        "## テーマETFランキング Top10",
        table(theme_etf, 10),
        "",
        "## small_growth_high_vol_ranking",
        table(small, 20),
        "",
        "## leveraged_etf_watch",
        table(lev, 20),
        "",
        "## strong_watch",
        table(strong, 30),
        "",
        "## wait_pullback",
        table(pullback, 30),
        "",
        "## TradingView監視リスト",
        "```text",
        "\n".join(watch_codes),
        "```",
    ]
    (OUT_DIR / f"today_easy_trend_candidates_v2_{date_s}.md").write_text("\n".join(md) + "\n", encoding="utf-8")


def filter_improvement_report(stats: pd.DataFrame, scored_latest: pd.DataFrame) -> None:
    df = apply_v2_filters(scored_latest, "etf_split")
    inv = df[df["inverse_etf_flag"]]
    lev = df[df["leveraged_etf_flag"]]
    rows = []
    for stage, label in STAGES:
        r = stats[(stats["stage"].eq(stage)) & (stats["exit_rule"].eq("Exit A")) & (stats["sizing"].eq("最大損失5,000円"))].iloc[0]
        rows.append([label, int(r["count"]), pct(r["avg_return_pct"]), pct(r["win_rate_pct"]), f"{r['pf']:.2f}", yen(r["max_dd_yen"]), pct(r["stop8_rate_pct"])])
    md = [
        "# Easy Trend Filter Improvement",
        "",
        "## 追加フィルタ",
        "- インバースETF: 除外。1459などのダブルインバース/ベア型は強トレンド銘柄BOTの対象外。",
        "- レバレッジETF: 本体ランキングから外し、leveraged_etf_watch に分離。",
        "- テーマETF: theme_etf_ranking に分離し、個別株ランキングと混ぜない。",
        "- 25日線乖離+25%以上、5日+30%以上、20日+80%以上は押し目待ち。",
        "- 長い上ヒゲ、ギャップアップ陰線、売買代金急増後の弱い終値はavoid寄り。",
        "- バイオ/赤字材料株は special_watch に分離。",
        "",
        "## 今日除外されたインバースETF",
        table(inv, 20),
        "",
        "## 今日別枠にしたレバETF",
        table(lev, 20),
        "",
        "## 段階別比較（Exit A / 最大損失5,000円）",
        md_table(["ルール", "件数", "平均", "勝率", "PF", "最大DD", "-8到達"], rows),
    ]
    (OUT_DIR / "easy_trend_filter_improvement.md").write_text("\n".join(md) + "\n", encoding="utf-8")


def main() -> None:
    args = parse_args()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    daily = load_daily(args.daily)
    daily = daily[daily["date"] >= pd.Timestamp(args.start)].copy()
    features = add_features(daily)
    scored = build_scored_frame(rough_candidates(features))
    scored = add_v2_filter_columns(scored).sort_values(["date", "easy_trend_score"], ascending=[True, False]).reset_index(drop=True)
    stats, trades_by_key, signals_by_stage = summary_rows(features, scored)
    validation_report(stats, trades_by_key, signals_by_stage, scored)
    loss_pattern_report(scored, features)
    win_pattern_report(trades_by_key[("current", "Exit A")], scored, features)
    latest = features["date"].max().normalize()
    latest_scored = build_scored_frame(features[features["date"].dt.normalize().eq(latest)].copy())
    latest_scored = add_v2_filter_columns(latest_scored)
    daily_v2_report(latest_scored, latest)
    filter_improvement_report(stats, latest_scored)
    print(f"latest_date: {latest.date().isoformat()}")
    print("wrote v2 reports")


if __name__ == "__main__":
    main()
