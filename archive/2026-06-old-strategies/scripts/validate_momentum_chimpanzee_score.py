#!/usr/bin/env python3
from __future__ import annotations

import pandas as pd

from momentum_chimpanzee_lib import OUT_DIR, add_momentum_features, backtest, grouped_stats, load_source_daily, md_table, pattern_signals, position_sizing


VALIDATION_MD = OUT_DIR / "momentum_chimpanzee_score_validation.md"
SIZING_MD = OUT_DIR / "momentum_chimpanzee_position_sizing.md"
DAILY_RULE_MD = OUT_DIR / "momentum_chimpanzee_daily_rule_proposal.md"


def fp(v):
    if v == "" or pd.isna(v):
        return "-"
    return f"{float(v):.2f}%"


def main() -> None:
    daily, source, _ = load_source_daily()
    add_momentum_features(daily)
    signals = pattern_signals(daily)
    trades = backtest(signals, daily)
    stats = grouped_stats(trades)
    sizing = position_sizing(trades)

    bucket_rows = []
    if not trades.empty:
        trades = trades.copy()
        trades["score_bucket"] = pd.cut(trades["chimpanzee_score"], bins=[-1, 64, 74, 84, 100], labels=["64以下", "65-74", "75-84", "85以上"])
        for keys, g in trades.groupby(["score_bucket", "exit_rule"], observed=False):
            if g.empty:
                continue
            r = grouped_stats(g).head(1)
            if r.empty:
                continue
            row = r.iloc[0]
            bucket_rows.append([keys[0], keys[1], int(row["count"]), fp(row["avg_return_pct"]), fp(row["median_return_pct"]), fp(row["win_rate_pct"]), row["pf"], fp(row["max_dd_pct"]), fp(row["hit20_rate_pct"]), fp(row["hit50_rate_pct"])])
    VALIDATION_MD.write_text(
        "\n".join(
            [
                "# Momentum Chimpanzee Score 検証",
                "",
                f"データソース: {source}",
                "",
                "## スコア定義",
                "- 価格モメンタム 25点",
                "- 資金流入 25点",
                "- 相対強度 20点",
                "- テーマ・事業実態 15点",
                "- SNS・掲示板熱量 10点",
                "- リスク減点 最大30点",
                "",
                "## 判定",
                "- 85点以上: 実弾候補",
                "- 75〜84点: 監視候補",
                "- 65〜74点: テーマ監視",
                "- danger多い: 押し目待ち",
                "- 分割関連/売買代金不足: 除外",
                "",
                "## スコア帯別",
                md_table(["score_bucket", "exit", "件数", "平均", "中央値", "勝率", "PF", "最大DD", "+20", "+50"], bucket_rows),
                "",
                "## 最終提案",
                "- 既存trend_scoreは補助に残す。",
                "- 主戦略はMomentum Chimpanzee Scoreで、テーマ・資金流入・相対強度を重視する。",
                "- score>=85でもdangerが多い場合は押し目待ち。",
                "- 小型枠はTop2000内で正式採用候補。ただしscore>=85は件数不足のため、75〜84点帯とパターン条件を併用して監視から始める。",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    size_rows = []
    if not sizing.empty:
        for r in sizing.sort_values(["total_return_pct"], ascending=False).itertuples(index=False):
            size_rows.append([r.scheme, r.max_positions, f"{r.final_asset:,.0f}円", fp(r.total_return_pct), fp(r.max_dd_pct), f"{r.max_loss_yen:,.0f}円" if r.max_loss_yen != "" else "-", r.max_consecutive_losses, r.trades, r.yearly_pnl, r.max_profit_trade])
    SIZING_MD.write_text(
        "\n".join(
            [
                "# モメンタムチンパンジー ロット検証",
                "",
                f"データソース: {source}",
                "",
                md_table(["方式", "同時保有", "最終資産", "総R", "最大DD", "最大損失", "最大連敗", "取引数", "年別損益", "最大利益取引"], size_rows),
                "",
                "実弾投入するなら、初期は最大損失5,000円〜1万円方式が妥当。",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    DAILY_RULE_MD.write_text(
        "\n".join(
            [
                "# Momentum Chimpanzee 日次ルール提案",
                "",
                "## レポート出力",
                "- output/today_momentum_chimpanzee_candidates_YYYY-MM-DD.md",
                "- output/today_momentum_chimpanzee_candidates_YYYY-MM-DD.csv",
                "- output/momentum_chimpanzee_watchlist_YYYY-MM-DD.txt",
                "",
                "## 日次分類",
                "- 実弾候補: score>=85、売買代金20日平均1億円以上、splitなし、danger少",
                "- 監視候補: 75〜84点、またはテーマ本命で資金流入あり",
                "- 押し目待ち: 強いが当日+15%以上/5日+40%以上/danger多",
                "- 危険な急騰: Pattern E",
                "",
                "## 最終条件",
                "- PER/PBR/貸借倍率/経済指標は買い判断に使わない",
                "- AI・半導体・電線・電力インフラ・ロボット・データセンター関連を優先",
                "- 売買代金20日平均5,000万円未満は除外",
                "- 実弾は最大損失5,000円〜1万円方式",
                "- 最初の出口はExit C（+10後建値）またはExit D（25日線割れ）を優先",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"signals={len(signals)} trades={len(trades)} sizing={len(sizing)}")


if __name__ == "__main__":
    main()
