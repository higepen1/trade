#!/usr/bin/env python3
from __future__ import annotations

import pandas as pd

from momentum_chimpanzee_lib import OUT_DIR, add_momentum_features, big_winner_cases, load_source_daily, md_table


SUMMARY_MD = OUT_DIR / "top2000_big_winners_summary.md"
CASES_CSV = OUT_DIR / "top2000_big_winners_cases.csv"
COMMON_MD = OUT_DIR / "top2000_big_winners_common_patterns.md"
FAILURE_MD = OUT_DIR / "top2000_big_winners_failure_patterns.md"


def fp(v):
    if v == "" or pd.isna(v):
        return "-"
    return f"{float(v):.2f}%"


def main() -> None:
    daily, source, path = load_source_daily()
    add_momentum_features(daily)
    cases = big_winner_cases(daily)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    cases.to_csv(CASES_CSV, index=False, encoding="utf-8-sig")

    summary_rows = [
        ["データソース", source],
        ["日足CSV", path],
        ["分析銘柄数", len(daily)],
        ["大上昇ケース数", len(cases)],
        ["大上昇コード数", cases["code"].nunique() if not cases.empty else 0],
        ["売買代金5,000万円以上かつ現実売買可", int(cases["tradable_50m"].sum()) if not cases.empty else 0],
        ["売買代金1億円以上かつ現実売買可", int(cases["tradable_100m"].sum()) if not cases.empty else 0],
        ["注意", "top2000未構築時はfallback_top500_plus_available_extraで暫定分析"],
    ]
    if not cases.empty:
        top = cases.sort_values("max_gain_60d_pct", ascending=False).head(30)
        top_rows = [
            [r.code, r.name, pd.Timestamp(r.signal_date).date(), r.theme_tags, fp(r.max_gain_20d_pct), fp(r.max_gain_40d_pct), fp(r.max_gain_60d_pct), fp(r.max_loss_60d_pct), f"{r.value_ratio:.2f}", f"{r.volume_ratio:.2f}", fp(r.rel20_pct), r.danger_flags or "-"]
            for r in top.itertuples(index=False)
        ]
    else:
        top_rows = []
    SUMMARY_MD.write_text(
        "\n".join(
            [
                "# Top2000 大上昇サマリー",
                "",
                md_table(["項目", "値"], summary_rows),
                "",
                "## 大上昇ケース上位",
                md_table(["code", "name", "date", "theme", "20d", "40d", "60d", "max_loss60", "value倍率", "vol倍率", "rel20", "danger"], top_rows),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    if not cases.empty:
        grouped = []
        for tag in sorted({t for tags in cases["theme_tags"].fillna("") for t in str(tags).split(";") if t}):
            g = cases[cases["theme_tags"].fillna("").str.contains(tag, regex=False)]
            grouped.append([tag, len(g), g["code"].nunique(), fp(g["max_gain_60d_pct"].median()), fp(g["rel20_pct"].median()), f"{g['value_ratio'].median():.2f}", int(g["tradable_100m"].sum())])
        flags = []
        for col, label in [("break20", "20日高値更新"), ("break60", "60日高値更新"), ("break_ytd", "年初来高値"), ("long_upper", "長い上ヒゲ")]:
            g = cases[cases[col] == True]
            flags.append([label, len(g), fp(g["max_gain_60d_pct"].median()) if len(g) else "-", int(g["tradable_100m"].sum()) if len(g) else 0])
    else:
        grouped = []
        flags = []
    COMMON_MD.write_text(
        "\n".join(
            [
                "# Top2000 大上昇共通点",
                "",
                "## テーマ別",
                md_table(["theme", "cases", "codes", "60d中央値", "rel20中央値", "value倍率中央値", "1億円流動性"], grouped),
                "",
                "## 価格・需給特徴",
                md_table(["feature", "cases", "60d中央値", "1億円流動性"], flags),
                "",
                "## 使える特徴量",
                "- 20日/60日高値更新",
                "- 売買代金倍率・出来高倍率",
                "- TOPIX比20日/60日",
                "- 売買代金20日平均",
                "- テーマタグと事業実態メモ",
                "",
                "## 使わない特徴量",
                "- PER/PBR/貸借倍率/経済指標は買い判断に使わない",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    if not cases.empty:
        fail_checks = [
            ["長い上ヒゲ", cases["danger_flags"].fillna("").str.contains("長い上ヒゲ", regex=False)],
            ["終値安値寄り", cases["danger_flags"].fillna("").str.contains("終値が安値寄り", regex=False)],
            ["ギャップアップ陰線", cases["danger_flags"].fillna("").str.contains("ギャップアップ陰線", regex=False)],
            ["当日+10%以上", cases["danger_flags"].fillna("").str.contains("当日\\+10%以上", regex=True)],
            ["売買代金不足", cases["value_avg20"] < 50_000_000],
        ]
        fail_rows = []
        for label, mask in fail_checks:
            g = cases[mask]
            fail_rows.append([label, len(g), g["code"].nunique(), fp(g["max_gain_60d_pct"].median()) if len(g) else "-", int(g["tradable_50m"].sum())])
    else:
        fail_rows = []
    FAILURE_MD.write_text(
        "\n".join(
            [
                "# Top2000 大上昇失敗・警戒パターン",
                "",
                md_table(["failure_feature", "cases", "codes", "60d中央値", "現実売買可"], fail_rows),
                "",
                "## 買ってはいけない特徴量",
                "- 分割/価格調整異常",
                "- 売買代金20日平均5,000万円未満",
                "- 当日+15%以上や直近5日+40%以上の過熱",
                "- 長い上ヒゲ、終値安値寄り、ギャップアップ陰線",
                "- 翌日大幅GUで期待値が消えたもの",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"source={source} cases={len(cases)}")


if __name__ == "__main__":
    main()
