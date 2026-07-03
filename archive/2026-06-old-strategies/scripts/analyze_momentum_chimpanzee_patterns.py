#!/usr/bin/env python3
from __future__ import annotations

import pandas as pd

from momentum_chimpanzee_lib import (
    CASE_CODES,
    OUT_DIR,
    add_momentum_features,
    backtest,
    business_reality_note,
    grouped_stats,
    load_source_daily,
    md_table,
    pattern_signals,
    theme_tags,
)


CASE_MD = OUT_DIR / "momentum_chimpanzee_case_studies.md"
BACKTEST_MD = OUT_DIR / "momentum_chimpanzee_pattern_backtest.md"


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

    case_rows = []
    for code in CASE_CODES:
        if code not in daily:
            case_rows.append([code, "データなし", "-", "-", "-", "-", "-", "-", "-", "-", "-", "-", "-", "-", "-", "-", "-", "分析対象外"])
            continue
        g = daily[code].copy()
        winners = g[(g["max_gain_20d_pct"] >= 20) | (g["max_gain_40d_pct"] >= 30) | (g["max_gain_60d_pct"] >= 50)].copy()
        if winners.empty:
            case_rows.append([code, g["name"].iloc[-1], "大上昇局面なし", "-", "-", "-", "-", "-", "-", "-", "-", "-", "-", "-", "-", ";".join(theme_tags(code, str(g["name"].iloc[-1]))), business_reality_note(code, str(g["name"].iloc[-1]), theme_tags(code, str(g["name"].iloc[-1])))])
            continue
        r = winners.sort_values("max_gain_60d_pct", ascending=False).iloc[0]
        i = int(r.name)
        buy_open = g.loc[i + 1, "open"] if i + 1 < len(g) else ""
        tags = theme_tags(code, str(r["name"]))
        case_rows.append(
            [
                code,
                r["name"],
                pd.Timestamp(r["date"]).date(),
                pd.Timestamp(g.loc[i + 1, "date"]).date() if i + 1 < len(g) else "-",
                f"{float(buy_open):.2f}" if buy_open != "" else "-",
                fp(r["max_gain_20d_pct"]),
                fp(r["max_gain_40d_pct"]),
                fp(r["max_gain_60d_pct"]),
                fp(r["max_loss_60d_pct"]),
                f"{float(r['volume_ratio']):.2f}",
                f"{float(r['value_ratio']):.2f}",
                fp(r["rel20_pct"]),
                bool(r["break20"]),
                bool(r["break60"]),
                bool(r["break_ytd"]),
                fp(r["dist_ma25_pct"]),
                fp(r["ret1_pct"]),
                bool(r["danger_long_upper"]),
                f"{float(r['close_position']):.2f}" if pd.notna(r["close_position"]) else "-",
                ";".join(tags),
                business_reality_note(code, str(r["name"]), tags),
            ]
        )
    CASE_MD.write_text(
        "\n".join(
            [
                "# モメンタムチンパンジー候補 ケーススタディ",
                "",
                f"データソース: {source}",
                "",
                md_table(
                    ["code", "name", "大上昇開始日", "買付想定日", "翌始値", "20d最大", "40d最大", "60d最大", "最大含み損", "vol倍率", "value倍率", "TOPIX比20", "20日高値", "60日高値", "年初来", "25日乖離", "当日R", "上ヒゲ", "終値位置", "テーマ", "事業実態メモ"],
                    case_rows,
                ),
                "",
                "パワーエックスはコード未確定/未上場扱いのため分析対象外。",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    rows = []
    if not stats.empty:
        for r in stats.sort_values(["pf", "avg_return_pct"], ascending=[False, False]).itertuples(index=False):
            rows.append([r.pattern, r.exit_rule, r.count, fp(r.avg_return_pct), fp(r.median_return_pct), fp(r.win_rate_pct), r.pf, fp(r.max_dd_pct), fp(r.max_profit_pct), fp(r.max_loss_pct), fp(r.hit10_rate_pct), fp(r.hit20_rate_pct), fp(r.hit30_rate_pct), fp(r.hit50_rate_pct), fp(r.hit100_rate_pct), fp(r.hit_minus8_rate_pct), fp(r.avg_max_gain_pct), fp(r.avg_max_loss_pct), r.avg_holding_days, r.yearly, r.top_contributors])
    BACKTEST_MD.write_text(
        "\n".join(
            [
                "# モメンタムチンパンジー パターン別バックテスト",
                "",
                f"データソース: {source}",
                "",
                md_table(["pattern", "exit", "件数", "平均", "中央値", "勝率", "PF", "最大DD", "最大利益", "最大損失", "+10", "+20", "+30", "+50", "+100", "-8", "平均最大含み益", "平均最大含み損", "平均保有", "年別", "銘柄別上位貢献"], rows),
                "",
                "件数が少なすぎる組み合わせは過信しない。",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"signals={len(signals)} trades={len(trades)}")


if __name__ == "__main__":
    main()
