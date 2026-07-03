#!/usr/bin/env python3
from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

from easy_trend_lib import (
    DEFAULT_DAILY,
    EXPECTANCY_COLUMNS,
    OUT_DIR,
    add_features,
    add_v2_filter_columns,
    apply_v2_filters,
    build_scored_frame,
    grade_sort_key,
    load_daily,
    md_table,
    num,
    pct,
)


THEMES = ["半導体", "AI", "メモリ", "電線", "データセンター", "電力インフラ", "ロボット", "防衛", "宇宙", "銅"]

OUTPUT_COLUMNS = [
    "code",
    "name",
    "close",
    "action",
    "final_grade",
    "trend_grade",
    "easy_grade",
    "timing_grade",
    "theme_grade",
    "risk_grade",
    "easy_trend_score",
    "trend_score",
    "easy_score",
    "momentum_score",
    "money_flow_score",
    "theme_score",
    "theme",
    "risk_reason",
    "buy_reason",
    "wait_reason",
    "one_line_judgement",
    "expectancy_grade",
    "historical_match_count",
    "avg_return_20d",
    "avg_return_40d",
    "win_rate_20d",
    "plus10_rate",
    "minus8_rate",
    "pf_20d",
    "avg_mae_20d",
    "similar_examples",
    "expectancy_comment",
    "instrument_type",
    "v2_action",
    "ma25_deviation_pct",
    "ma75_deviation_pct",
    "ma25",
    "low20",
    "ret5",
    "ret20",
    "ret60",
]


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Easy Trend Bot v2の日次銘柄選定評価を出力します。")
    p.add_argument("--daily", type=Path, default=DEFAULT_DAILY)
    return p.parse_args()


def grade(points: float, levels: list[tuple[float, str]]) -> str:
    for threshold, label in levels:
        if points >= threshold:
            return label
    return "D"


def trend_grade(row: pd.Series) -> str:
    points = 0
    points += 2 if bool(row.get("break20", False)) else 0
    points += 2 if bool(row.get("break60", False)) else 0
    points += 1 if bool(row.get("break_ytd", False)) else 0
    points += 1 if row["close"] > row.get("ma25", float("inf")) else 0
    points += 1 if row["close"] > row.get("ma75", float("inf")) else 0
    points += 1 if row.get("ret20", 0) >= 15 else 0
    points += 1 if row.get("ret60", 0) >= 30 else 0
    points += 1 if row.get("rel20", 0) >= 8 else 0
    return grade(points, [(9, "S"), (7, "A"), (5, "B"), (3, "C")])


def easy_grade(row: pd.Series) -> str:
    points = 0
    points += 2 if row.get("above_ma25_rate20", 0) >= 0.85 else 0
    points += 1 if row.get("bullish_rate20", 0) >= 0.55 else 0
    points += 1 if row.get("up_day_rate20", 0) >= 0.55 else 0
    points += 1 if row.get("avg_recovery_days20", 99) <= 2.5 else 0
    points += 1 if row.get("higher_high_count20", 0) >= 11 else 0
    points += 1 if row.get("higher_low_count20", 0) >= 11 else 0
    points += 1 if row.get("entry_plus3_avg_days", 99) <= 4 else 0
    points += 1 if row.get("drawdown20_pct", -99) >= -10 else 0
    return grade(points, [(8, "S"), (6, "A"), (4, "B"), (2, "C")])


def timing_grade(row: pd.Series) -> str:
    if row.get("v2_action") in ["excluded_inverse_etf", "avoid"] or bool(row.get("range_flag", False)):
        return "D"
    if row.get("v2_action") in ["leveraged_etf_watch", "special_watch", "theme_etf_watch"]:
        return "C"
    if row.get("ma25_deviation_pct", 0) >= 25 or row.get("ret5", 0) >= 30 or row.get("ret20", 0) >= 80:
        return "C"
    if -12 <= row.get("pullback_from_high20_pct", 0) <= -3 and row.get("close", 0) >= row.get("ma25", 10**18):
        return "S"
    if row.get("close", 0) >= row.get("ma25", 10**18) and row.get("ret5", 0) < 15:
        return "A"
    return "B"


def theme_grade(row: pd.Series) -> str:
    themes = str(row.get("theme", ""))
    if any(t in themes for t in ["半導体", "AI", "メモリ", "電線", "データセンター"]):
        return "S" if row.get("theme_score", 0) >= 8 else "A"
    if any(t in themes for t in ["電力インフラ", "ロボット", "防衛", "宇宙", "銅"]):
        return "A"
    if themes and themes != "-":
        return "B"
    return "D"


def risk_grade(row: pd.Series) -> str:
    if (
        row.get("v2_action") == "excluded_inverse_etf"
        or bool(row.get("bad_price_adjustment", False))
        or bool(row.get("split_taint", False))
    ):
        return "Avoid"
    if row.get("v2_action") in ["leveraged_etf_watch", "special_watch", "avoid"]:
        return "High"
    if row.get("ma25_deviation_pct", 0) >= 25 or row.get("ret20", 0) >= 80:
        return "High"
    if row.get("close_position", 1) <= 0.3 or row.get("upper_shadow_pct", 0) >= 4 or row.get("value_avg20", 0) < 100_000_000:
        return "Medium"
    return "Low"


def final_grade(row: pd.Series) -> str:
    if row["risk_grade"] == "Avoid" or row.get("v2_action") == "excluded_inverse_etf":
        return "X"
    if row["risk_grade"] == "High" and row.get("v2_action") in ["avoid", "special_watch", "leveraged_etf_watch"]:
        return "D"
    if row["risk_grade"] == "High":
        return "C"
    if row.get("instrument_type") != "individual_stock":
        return "B"
    if row["theme_grade"] == "D" and row["easy_trend_score"] < 80:
        return "B"
    if row["trend_grade"] in ["S", "A"] and row["easy_grade"] in ["S", "A"] and row["timing_grade"] in ["S", "A"] and row["risk_grade"] == "Low" and row["theme_grade"] in ["S", "A"]:
        return "S"
    if row["trend_grade"] in ["S", "A"] and row["easy_grade"] in ["S", "A", "B"] and row["risk_grade"] in ["Low", "Medium"]:
        return "A"
    if row["trend_grade"] in ["S", "A", "B"] and row["risk_grade"] != "Avoid":
        return "B"
    if row["trend_grade"] in ["S", "A"] and row["risk_grade"] == "High":
        return "C"
    return "D"


def risk_reason(row: pd.Series) -> str:
    reasons = []
    if row.get("v2_filter_reason", "-") != "-":
        reasons.append(str(row["v2_filter_reason"]))
    if bool(row.get("split_taint", False)):
        reasons.append("分割/価格調整の影響期間")
    if row.get("upper_shadow_pct", 0) >= 4:
        reasons.append("長い上ヒゲ")
    if row.get("close_position", 1) <= 0.3:
        reasons.append("終値安値寄り")
    if row.get("ma25_deviation_pct", 0) >= 25:
        reasons.append("25日線乖離+25%以上")
    if row.get("value_avg20", 0) < 100_000_000:
        reasons.append("流動性は実弾基準未満")
    return "、".join(dict.fromkeys(reasons)) if reasons else "-"


def wait_reason(row: pd.Series) -> str:
    if row["timing_grade"] == "C" and row.get("ma25_deviation_pct", 0) >= 25:
        return "短期過熱。25日線との距離が詰まるまで待つ"
    if row["final_grade"] == "A":
        return "押し目または再加速待ち"
    if row["final_grade"] == "B":
        return "監視止まり"
    if row["final_grade"] in ["D", "X"]:
        return "触らない"
    return "-"


def judgement(row: pd.Series) -> str:
    if row["final_grade"] == "X":
        return "除外対象。触らない"
    if row["risk_grade"] == "High":
        return "高スコアでもリスクが重い。今は追わない"
    if row["theme_grade"] in ["S", "A"] and row["timing_grade"] == "C":
        return f"{row['theme']}本命。トレンドは強いが短期過熱で押し目待ち"
    if row["theme_grade"] in ["S", "A"] and row["final_grade"] in ["S", "A"]:
        return f"{row['theme']}本命。簡単さもあり買い候補"
    if row["easy_grade"] in ["S", "A"] and row["theme_grade"] in ["C", "D"]:
        return "テーマ性は弱いが、値動きは簡単。監視止まり"
    if row.get("range_flag", False):
        return "レンジで難しい。触らない"
    return "強さはあるが決め手不足。監視"


def add_grades(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    out["trend_grade"] = out.apply(trend_grade, axis=1)
    out["easy_grade"] = out.apply(easy_grade, axis=1)
    out["timing_grade"] = out.apply(timing_grade, axis=1)
    out["theme_grade"] = out.apply(theme_grade, axis=1)
    out["risk_grade"] = out.apply(risk_grade, axis=1)
    out["final_grade"] = out.apply(final_grade, axis=1)
    out["trend_score"] = out["trend_strength"]
    out["momentum_score"] = out["relative_strength_score"]
    out["risk_reason"] = out.apply(risk_reason, axis=1)
    out["wait_reason"] = out.apply(wait_reason, axis=1)
    out["one_line_judgement"] = out.apply(judgement, axis=1)
    return out


def table(df: pd.DataFrame, limit: int = 30) -> str:
    rows = []
    for r in df.head(limit).itertuples(index=False):
        rows.append(
            [
                r.code,
                r.name,
                num(r.close),
                r.v2_action,
                r.final_grade,
                r.trend_grade,
                r.easy_grade,
                r.timing_grade,
                r.theme_grade,
                r.risk_grade,
                int(r.easy_trend_score),
                getattr(r, "expectancy_grade", "-"),
                pct(getattr(r, "avg_return_20d", "")),
                pct(getattr(r, "plus10_rate", "")),
                pct(getattr(r, "minus8_rate", "")),
                f"{getattr(r, 'pf_20d', '-'):.2f}" if isinstance(getattr(r, "pf_20d", None), (int, float)) and pd.notna(getattr(r, "pf_20d", None)) else "-",
                r.theme,
                r.risk_reason,
                getattr(r, "expectancy_comment", "-"),
                r.one_line_judgement,
            ]
        )
    return md_table(["code", "name", "close", "action", "final", "trend", "easy", "timing", "themeG", "risk", "score", "exp", "20d", "+10", "-8", "PF", "theme", "risk_reason", "expectancy_comment", "judgement"], rows) if rows else "該当なし"


def theme_rows(df: pd.DataFrame) -> list[list[object]]:
    rows = []
    for theme in THEMES:
        x = df[df["theme"].astype(str).str.contains(theme, regex=False, na=False)].copy()
        if x.empty:
            continue
        rows.append(
            [
                theme,
                len(x),
                f"{x['easy_trend_score'].mean():.1f}",
                f"{x['trend_strength'].mean():.1f}",
                f"{x['easy_score'].mean():.1f}",
                f"{x['money_flow_score'].mean():.1f}",
                int(x["final_grade"].isin(["S", "A"]).sum()),
                ", ".join(x.sort_values("easy_trend_score", ascending=False)["code"].astype(str).head(5)),
            ]
        )
    return sorted(rows, key=lambda r: (r[6], float(r[2])), reverse=True)


def write_grade_definition() -> None:
    path = OUT_DIR / "easy_trend_grade_definition.md"
    path.write_text(
        "\n".join(
            [
                "# Easy Trend Grade Definition",
                "",
                "## Trend Grade",
                "20日高値、60日高値、年初来高値、25日線上、75日線上、20日/60日リターン、TOPIX比で S/A/B/C/D 判定。",
                "",
                "## Easy Grade",
                "押し目の浅さ、25日線上の日数、下落後の戻り、陽線率、高値安値切り上げ、建値から+3%へ離れやすいかで判定。",
                "",
                "## Timing Grade",
                "今買える位置か、押し目待ちか、過熱か、レンジかで判定。",
                "",
                "## Theme Grade",
                "半導体、AI、メモリ、電線、データセンター、電力インフラ、ロボット、防衛、宇宙、銅を優先。",
                "",
                "## Risk Grade",
                "Low / Medium / High / Avoid。上ヒゲ、終値安値寄り、GU陰線、急騰過熱、低流動性、インバース、レバETF、価格調整異常で判定。",
                "",
                "## Final Grade",
                "- S: 実弾候補",
                "- A: 強い。押し目・再加速で買い候補",
                "- B: 監視",
                "- C: 強いが難しい。追わない",
                "- D: 触らない",
                "- X: 除外",
            ]
        )
        + "\n",
        encoding="utf-8",
    )


def merge_expectancy(df: pd.DataFrame, latest: pd.Timestamp) -> pd.DataFrame:
    out = df.copy()
    for col in EXPECTANCY_COLUMNS:
        if col not in out.columns:
            out[col] = "" if col in {"expectancy_grade", "max_gain_case", "max_loss_case", "similar_examples", "expectancy_comment"} else pd.NA
    path = OUT_DIR / f"easy_trend_historical_expectancy_{latest.date().isoformat()}.csv"
    if not path.exists():
        out["expectancy_grade"] = out["expectancy_grade"].replace("", "未計算")
        out["expectancy_comment"] = out["expectancy_comment"].replace("", "過去類似期待値は未計算。analyze_easy_trend_historical_expectancy.py を実行")
        return out
    exp = pd.read_csv(path, dtype={"code": str})
    keep = ["code"] + [c for c in EXPECTANCY_COLUMNS if c in exp.columns]
    out = out.drop(columns=[c for c in EXPECTANCY_COLUMNS if c in out.columns], errors="ignore")
    out = out.merge(exp[keep], on="code", how="left")
    out["expectancy_grade"] = out["expectancy_grade"].fillna("X")
    out["expectancy_comment"] = out["expectancy_comment"].fillna("類似件数不足。スコアは高いが過去検証上の信頼度は低い")
    return out


def main() -> None:
    args = parse_args()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    daily = load_daily(args.daily)
    features = add_features(daily)
    latest = features["date"].max().normalize()
    latest_features = features[features["date"].dt.normalize().eq(latest)].copy()
    scored = build_scored_frame(latest_features)
    scored = add_v2_filter_columns(scored)
    scored = apply_v2_filters(scored, "etf_split")
    df = add_grades(scored)
    df = merge_expectancy(df, latest)
    # 価格異常検知ログ(分割/併合疑い)
    anomaly_days = int(features["bad_price_adjustment"].fillna(False).sum())
    anomaly_codes = int(features.loc[features["bad_price_adjustment"].fillna(False), "code"].nunique())
    taint_today = int(latest_features["split_taint"].fillna(False).sum()) if "split_taint" in latest_features.columns else 0
    print(f"price_adjustment_anomaly_days={anomaly_days} anomaly_codes={anomaly_codes} split_taint_today={taint_today}")
    df["final_grade_rank"] = df["final_grade"].map(grade_sort_key)
    df = df.sort_values(["final_grade_rank", "easy_trend_score", "trend_strength", "easy_score"], ascending=[True, False, False, False])

    date_s = latest.date().isoformat()
    csv_path = OUT_DIR / f"today_easy_trend_evaluation_{date_s}.csv"
    md_path = OUT_DIR / f"today_easy_trend_evaluation_{date_s}.md"
    theme_path = OUT_DIR / f"easy_trend_theme_ranking_{date_s}.md"
    df[OUTPUT_COLUMNS].to_csv(csv_path, index=False, encoding="utf-8-sig")

    theme_rank = theme_rows(df)
    easiest_theme = theme_rank[0][0] if theme_rank else "-"
    strongest_theme = sorted(theme_rank, key=lambda r: float(r[3]), reverse=True)[0][0] if theme_rank else "-"

    individual_sa = df[(df["instrument_type"].eq("individual_stock")) & (df["final_grade"].isin(["S", "A"]))]
    etf = df[df["instrument_type"].eq("theme_etf")]
    dont_buy = df[(df["easy_trend_score"] >= 65) & (df["final_grade"].isin(["C", "D", "X"]))]
    pullback = df[(df["final_grade"].isin(["A", "B"])) & (df["timing_grade"].eq("C"))]
    reaccel = df[(df["final_grade"].isin(["A", "B"])) & (df["timing_grade"].isin(["A", "B"])) & (df["ret5"] < 10)]
    ranking = df[~df["final_grade"].eq("X")].sort_values(["final_grade_rank", "easy_trend_score"], ascending=[True, False]).head(30)

    md = [
        f"# 今日のEasy Trend銘柄選定評価 {date_s}",
        "",
        "## 今日の結論",
        f"- 今日の一番簡単なテーマ: {easiest_theme}",
        f"- 今日の一番強いテーマ: {strongest_theme}",
        f"- 個別株S/A候補: {len(individual_sa)}",
        f"- 実弾候補S: {int(df['final_grade'].eq('S').sum())}",
        f"- A候補: {int(df['final_grade'].eq('A').sum())}",
        "",
        "## 今日の個別株S/A候補",
        table(individual_sa, 30),
        "",
        "## 今日のETFテーマ温度計",
        table(etf.sort_values("easy_trend_score", ascending=False), 20),
        "",
        "## 今日の買ってはいけない強そうな銘柄",
        table(dont_buy.sort_values("easy_trend_score", ascending=False), 30),
        "",
        "## 今日の押し目待ち本命",
        table(pullback.sort_values("easy_trend_score", ascending=False), 30),
        "",
        "## 今日の再加速待ち本命",
        table(reaccel.sort_values("easy_trend_score", ascending=False), 30),
        "",
        "## 今日の総合ランキング Top30",
        table(ranking, 30),
    ]
    md_path.write_text("\n".join(md) + "\n", encoding="utf-8")

    theme_md = [
        f"# Easy Trend Theme Ranking {date_s}",
        "",
        md_table(["theme", "銘柄数", "平均score", "平均trend", "平均easy", "平均flow", "S/A数", "上位code"], theme_rank),
    ]
    theme_path.write_text("\n".join(theme_md) + "\n", encoding="utf-8")
    write_grade_definition()

    print(f"latest_date: {date_s}")
    print(f"evaluation_md: {md_path}")
    print(f"evaluation_csv: {csv_path}")
    print(f"theme_md: {theme_path}")


if __name__ == "__main__":
    main()
