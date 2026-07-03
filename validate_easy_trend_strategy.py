#!/usr/bin/env python3
from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

from easy_trend_lib import (
    CASE_STUDY_CODES,
    DEFAULT_DAILY,
    OUT_DIR,
    add_features,
    apply_sizing,
    build_scored_frame,
    load_daily,
    md_table,
    pct,
    simulate_exit,
    summarize_trades,
    yen,
)


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Easy Trend Stock BotをTop2000で検証します。")
    p.add_argument("--daily", type=Path, default=DEFAULT_DAILY)
    p.add_argument("--start", default="2021-06-01")
    return p.parse_args()


def build_signals(scored: pd.DataFrame) -> pd.DataFrame:
    x = scored[
        (scored["date"] >= scored["date"].min())
        & (scored["action"].isin(["buy_candidate", "strong_watch"]))
        & (scored["easy_trend_score"] >= 70)
        & (scored["value_avg20"] >= 50_000_000)
        & (~scored["bad_price_adjustment"].fillna(False))
    ].copy()
    x = x.sort_values(["date", "easy_trend_score", "trend_strength", "money_flow_score"], ascending=[True, False, False, False])
    return x.groupby("date", as_index=False).head(1).reset_index(drop=True)


def trades_for(by_code: dict[str, pd.DataFrame], signals: pd.DataFrame, exit_rule: str, max_positions: int) -> pd.DataFrame:
    active: list[pd.Timestamp] = []
    rows = []
    for sig in signals.sort_values("date").itertuples(index=False):
        sig_date = pd.Timestamp(sig.date)
        active = [d for d in active if d > sig_date]
        if len(active) >= max_positions:
            continue
        g = by_code[str(sig.code)]
        locs = g.index[g["date"].eq(sig_date)].tolist()
        if not locs:
            continue
        trade = simulate_exit(g, locs[0], exit_rule)
        if trade is None:
            continue
        item = trade.__dict__
        item["score"] = int(sig.easy_trend_score)
        rows.append(item)
        active.append(trade.exit_date)
    return pd.DataFrame(rows)


def stats_tables(all_trades: dict[tuple[str, int], pd.DataFrame]) -> tuple[str, pd.DataFrame]:
    sizing_methods = ["最大損失5,000円", "最大損失1万円", "最大損失2万円", "10万円固定", "20万円固定", "100株固定"]
    rows = []
    detailed = []
    for (exit_rule, max_positions), trades in all_trades.items():
        for sizing in sizing_methods:
            sized = apply_sizing(trades, sizing) if not trades.empty else trades.assign(pnl_yen=[])
            st = summarize_trades(sized, sizing)
            st["exit_rule"] = exit_rule
            st["max_positions"] = max_positions
            detailed.append(st)
            rows.append(
                [
                    exit_rule,
                    max_positions,
                    sizing,
                    st["count"],
                    pct(st["avg_return_pct"]),
                    pct(st["median_return_pct"]),
                    pct(st["win_rate_pct"]),
                    "inf" if st["pf"] == float("inf") else f"{st['pf']:.2f}",
                    yen(st["max_dd_yen"]),
                    yen(st["max_loss_yen"]),
                    st["max_consecutive_losses"],
                    pct(st.get("hit10_rate_pct", 0)),
                    pct(st.get("hit20_rate_pct", 0)),
                    pct(st.get("hit30_rate_pct", 0)),
                    pct(st.get("hit50_rate_pct", 0)),
                    pct(st.get("stop8_rate_pct", 0)),
                    pct(st.get("avg_mfe_pct", 0)),
                    pct(st.get("avg_mae_pct", 0)),
                    f"{st.get('avg_hold_days', 0):.1f}",
                    st.get("best_trade", "-"),
                    st.get("worst_trade", "-"),
                ]
            )
    headers = [
        "出口",
        "同時保有",
        "ロット",
        "件数",
        "平均R",
        "中央値",
        "勝率",
        "PF",
        "最大DD",
        "最大損失",
        "最大連敗",
        "+10到達",
        "+20到達",
        "+30到達",
        "+50到達",
        "-8到達",
        "平均MFE",
        "平均MAE",
        "平均保有",
        "最大利益銘柄",
        "最大損失銘柄",
    ]
    return md_table(headers, rows), pd.DataFrame(detailed)


def yearly_table(trades: pd.DataFrame) -> str:
    if trades.empty:
        return "該当なし"
    x = trades.copy()
    x["year"] = pd.to_datetime(x["entry_date"]).dt.year
    rows = []
    for year, g in x.groupby("year"):
        rows.append([year, len(g), pct(g["return_pct"].mean()), pct(g["return_pct"].median()), pct((g["return_pct"] > 0).mean() * 100)])
    return md_table(["年", "件数", "平均", "中央値", "勝率"], rows)


def case_studies(scored: pd.DataFrame) -> str:
    rows = []
    for code in CASE_STUDY_CODES:
        g = scored[scored["code"].eq(code)].sort_values("date")
        if g.empty:
            rows.append([code, "-", "データなし", "-", "-", "-", "Top2000日足に存在しない"])
            continue
        high_score = g["easy_trend_score"].max()
        first80 = g[g["easy_trend_score"] >= 80]
        latest = g.iloc[-1]
        picked = not first80.empty
        first_date = first80.iloc[0]["date"].date().isoformat() if picked else "-"
        max_ret60 = g["ret60"].max()
        reason = "拾えた" if picked else "80点未満。テーマ/資金流入/高値更新またはレンジ判定を確認"
        rows.append(
            [
                code,
                latest["name"],
                "yes" if picked else "no",
                first_date,
                int(high_score),
                latest["action"],
                pct(max_ret60),
                reason,
            ]
        )
    return md_table(["code", "name", "拾えたか", "初回80点日", "最高点", "最新分類", "最大60日R", "確認"], rows)


def main() -> None:
    args = parse_args()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    daily = load_daily(args.daily)
    daily = daily[daily["date"] >= pd.Timestamp(args.start)].copy()
    features = add_features(daily)
    rough = features[
        (features["value_avg20"] >= 50_000_000)
        & (features["ma75"].notna())
        & (
            features["break20"].fillna(False)
            | features["break60"].fillna(False)
            | features["break_ytd"].fillna(False)
            | (features["ret20"] >= 10)
            | (features["ret60"] >= 18)
            | (features["rel20"] >= 8)
            | (features["code"].isin(CASE_STUDY_CODES))
        )
    ].copy()
    scored = build_scored_frame(rough)
    scored = scored.sort_values(["date", "easy_trend_score"], ascending=[True, False]).reset_index(drop=True)
    signals = build_signals(scored)

    all_trades: dict[tuple[str, int], pd.DataFrame] = {}
    signal_codes = set(signals["code"].astype(str))
    by_code = {
        c: g.sort_values("date").reset_index(drop=True)
        for c, g in features[features["code"].astype(str).isin(signal_codes)].groupby("code", sort=False)
    }
    for exit_rule in ["Exit A", "Exit B", "Exit C", "Exit D"]:
        for max_positions in [1, 2]:
            all_trades[(exit_rule, max_positions)] = trades_for(by_code, signals, exit_rule, max_positions)
    stats_md, stats_df = stats_tables(all_trades)
    base = all_trades[("Exit A", 1)]
    trades_csv = OUT_DIR / "easy_trend_strategy_trades.csv"
    stats_csv = OUT_DIR / "easy_trend_strategy_validation.csv"
    if not base.empty:
        base.to_csv(trades_csv, index=False, encoding="utf-8-sig")
    stats_df.to_csv(stats_csv, index=False, encoding="utf-8-sig")

    md = [
        "# Easy Trend Stock Bot 検証",
        "",
        f"データ: {args.daily}",
        f"期間開始: {args.start}",
        f"シグナル数: {len(signals)}",
        "",
        "## 検証条件",
        "- signal_date翌営業日始値で買う。",
        "- 未来情報はシグナル計算に使わない。",
        "- 売買代金20日平均5,000万円未満、価格調整異常は除外。",
        "- 1日複数候補ならEasy Trend Score最上位のみ。",
        "- 同時保有1銘柄と2銘柄を比較。",
        "- 100株固定は参考のみ。",
        "",
        "## 出口・ロット比較",
        stats_md,
        "",
        "## 年別成績（Exit A / 同時保有1）",
        yearly_table(base),
        "",
        "## ケーススタディ",
        case_studies(build_scored_frame(features[features["code"].isin(CASE_STUDY_CODES)].copy())),
        "",
        "## 判定",
        "- 初期実弾は最大損失5,000円方式を優先。",
        "- 本命だけ最大損失1万円まで引き上げる。",
        "- +10%到達後に建値撤退、または25日線割れを初期出口の候補にする。",
        "- PER/PBR/貸借倍率/経済指標は買い判断に使わない。",
    ]
    path = OUT_DIR / "easy_trend_strategy_validation.md"
    path.write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"signals: {len(signals)}")
    print(f"validation: {path}")
    print(f"stats_csv: {stats_csv}")
    print(f"trades_csv: {trades_csv}")


if __name__ == "__main__":
    main()
