#!/usr/bin/env python3
from __future__ import annotations

import argparse
import math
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
    pct,
    profit_factor,
)
from enhance_easy_trend_v2 import rough_candidates
from generate_today_easy_trend_evaluation import THEMES, add_grades


FOCUS_CODES = ["285A", "8035", "4062", "5016", "6857", "6146", "5803", "5801"]
EXPECTANCY_THEMES = ["メモリ", "半導体", "AI", "半導体製造装置", "半導体材料", "電線", "データセンター", "電力インフラ", "ロボット", "銅", "防衛", "宇宙"]
GRADE_ORDER = {"D": 0, "C": 1, "B": 2, "A": 3, "S": 4, "Avoid": 0, "High": 1, "Medium": 2, "Low": 3}


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Easy Trendの過去類似局面期待値を計算します。")
    p.add_argument("--daily", type=Path, default=DEFAULT_DAILY)
    p.add_argument("--start", default="2021-06-01")
    p.add_argument("--max-history", type=int, default=80000)
    return p.parse_args()


def add_future_outcomes(features: pd.DataFrame) -> pd.DataFrame:
    frames = []
    for _, g in features.groupby("code", sort=False):
        x = g.sort_values("date").copy()
        close = x["close"].astype(float)
        high = x["high"].astype(float)
        low = x["low"].astype(float)
        for d in [5, 10, 20, 40]:
            x[f"future_return_{d}d"] = (close.shift(-d) / close - 1) * 100
        x["future_mfe_20d"] = (high.shift(-1).rolling(20).max().shift(-19) / close - 1) * 100
        x["future_mae_20d"] = (low.shift(-1).rolling(20).min().shift(-19) / close - 1) * 100
        days_plus10 = []
        days_minus8 = []
        highs = high.to_numpy()
        lows = low.to_numpy()
        closes = close.to_numpy()
        for i in range(len(x)):
            p10 = math.nan
            m8 = math.nan
            for j in range(i + 1, min(i + 21, len(x))):
                if math.isnan(p10) and highs[j] >= closes[i] * 1.10:
                    p10 = j - i
                if math.isnan(m8) and lows[j] <= closes[i] * 0.92:
                    m8 = j - i
                if not math.isnan(p10) and not math.isnan(m8):
                    break
            days_plus10.append(p10)
            days_minus8.append(m8)
        x["future_days_to_plus10"] = days_plus10
        x["future_days_to_minus8"] = days_minus8
        frames.append(x)
    return pd.concat(frames, ignore_index=True)


def prepare_scored(features: pd.DataFrame, latest: pd.Timestamp, args: argparse.Namespace) -> tuple[pd.DataFrame, pd.DataFrame]:
    historical_base = rough_candidates(features)
    historical_base = historical_base[historical_base["date"].lt(latest)].copy()
    # 分割/価格調整の影響期間は未来リターンが汚染されるため期待値プールから除外する。
    if "split_taint" in historical_base.columns:
        tainted = int(historical_base["split_taint"].fillna(False).sum())
        if tainted:
            print(f"expectancy_pool_split_taint_excluded={tainted}")
        historical_base = historical_base[~historical_base["split_taint"].fillna(False)].copy()
    historical_base = historical_base.dropna(subset=["future_return_20d"])
    if len(historical_base) > args.max_history:
        historical_base = historical_base.sort_values(["date", "easy_trend_score" if "easy_trend_score" in historical_base.columns else "value_avg20"], ascending=[False, False]).head(args.max_history).copy()
    hist = build_scored_frame(historical_base)
    hist = add_v2_filter_columns(hist)
    hist = apply_v2_filters(hist, "etf_split")
    hist = add_grades(hist)

    today_base = features[features["date"].dt.normalize().eq(latest)].copy()
    today = build_scored_frame(today_base)
    today = add_v2_filter_columns(today)
    today = apply_v2_filters(today, "etf_split")
    today = add_grades(today)
    return hist.reset_index(drop=True), today.reset_index(drop=True)


def theme_set(value: object) -> set[str]:
    text = str(value)
    if text in {"", "-", "nan"}:
        return set()
    return {x.strip() for x in text.split(",") if x.strip() and x.strip() != "-"}


def similarity(current: pd.Series, hist: pd.DataFrame) -> pd.Series:
    score = pd.Series(100.0, index=hist.index)
    score -= (hist["easy_trend_score"].astype(float) - float(current["easy_trend_score"])).abs().clip(0, 25) * 0.8
    for col, weight in [("trend_grade", 5), ("easy_grade", 5), ("risk_grade", 5)]:
        cur = GRADE_ORDER.get(str(current[col]), 0)
        diff = hist[col].map(lambda x: abs(GRADE_ORDER.get(str(x), 0) - cur))
        score -= diff * weight
    score -= (hist["timing_grade"].ne(current["timing_grade"]).astype(float) * 10)
    score -= (hist["v2_action"].ne(current["v2_action"]).astype(float) * 6)
    for col, scale, cap in [
        ("ret5", 0.25, 8),
        ("ret20", 0.18, 10),
        ("ret60", 0.10, 10),
        ("value_ratio", 3.0, 8),
        ("volume_ratio", 3.0, 8),
        ("ma25_deviation_pct", 0.25, 10),
        ("pullback_from_high20_pct", 0.25, 8),
    ]:
        score -= (hist[col].astype(float) - float(current.get(col, 0))).abs().mul(scale).clip(0, cap)
    cur_themes = theme_set(current.get("theme"))
    if cur_themes:
        same_theme = hist["theme"].map(lambda x: bool(cur_themes & theme_set(x)))
        score += same_theme.astype(float) * 6
    return score.clip(0, 100)


def expectancy_grade(count: int, pf: float, plus10: float, minus8: float, avg20: float) -> str:
    if count < 10:
        return "X"
    if count >= 20 and pf >= 2.5 and plus10 >= 60 and minus8 < 35:
        return "S"
    if count >= 15 and pf >= 2.0 and plus10 >= 50 and minus8 < 45:
        return "A"
    if count >= 10 and pf >= 1.3 and avg20 > 0:
        return "B"
    if count >= 10 and 0.8 <= pf < 1.3:
        return "C"
    return "D"


def comment(row: dict[str, object], current: pd.Series) -> str:
    if row["expectancy_grade"] == "X":
        return "類似件数不足。スコアは高いが過去検証上の信頼度は低い"
    if row["plus10_rate"] >= 60 and row["minus8_rate"] < 45:
        if current.get("timing_grade") == "C":
            return "過去類似局面では+10%到達率が高く、期待値あり。ただし短期過熱のため押し目待ち"
        return "過去類似局面では+10%到達率が高く、期待値あり"
    if row["pf_20d"] >= 2.0 and current.get("theme_grade") in ["S", "A"]:
        return "テーマ本命かつ過去類似PFが高い。S/A候補発生時は実弾候補"
    if row["minus8_rate"] >= 45:
        return "トレンドは強いが、類似局面では-8%到達率も高く追いかけ注意"
    return "過去類似局面は中立。Gradeとタイミングを優先"


def summarize_matches(current: pd.Series, matches: pd.DataFrame) -> dict[str, object]:
    if matches.empty:
        base = {c: "" for c in EXPECTANCY_COLUMNS}
        base.update({"expectancy_grade": "X", "historical_match_count": 0, "high_similarity_count": 0, "medium_similarity_count": 0, "expectancy_comment": "類似件数不足。スコアは高いが過去検証上の信頼度は低い"})
        return base
    r20 = matches["future_return_20d"].dropna()
    pf = profit_factor(r20)
    plus10 = float((matches["future_mfe_20d"] >= 10).mean() * 100)
    minus8 = float((matches["future_mae_20d"] <= -8).mean() * 100)
    avg20 = float(r20.mean()) if not r20.empty else 0.0
    count = len(matches)
    examples = matches.sort_values("similarity_score", ascending=False).head(10)
    ex = "; ".join(f"{r.code}:{pd.Timestamp(r.date).date()}({r.similarity_score:.0f})" for r in examples.itertuples(index=False))
    max_gain = matches.sort_values("future_return_20d", ascending=False).iloc[0]
    max_loss = matches.sort_values("future_return_20d", ascending=True).iloc[0]
    row = {
        "historical_match_count": count,
        "high_similarity_count": int((matches["similarity_score"] >= 80).sum()),
        "medium_similarity_count": int((matches["similarity_score"] >= 70).sum()),
        "avg_return_5d": float(matches["future_return_5d"].mean()),
        "avg_return_10d": float(matches["future_return_10d"].mean()),
        "avg_return_20d": avg20,
        "avg_return_40d": float(matches["future_return_40d"].mean()),
        "median_return_20d": float(matches["future_return_20d"].median()),
        "win_rate_20d": float((matches["future_return_20d"] > 0).mean() * 100),
        "plus5_rate": float((matches["future_mfe_20d"] >= 5).mean() * 100),
        "plus10_rate": plus10,
        "plus20_rate": float((matches["future_mfe_20d"] >= 20).mean() * 100),
        "minus5_rate": float((matches["future_mae_20d"] <= -5).mean() * 100),
        "minus8_rate": minus8,
        "avg_mfe_20d": float(matches["future_mfe_20d"].mean()),
        "avg_mae_20d": float(matches["future_mae_20d"].mean()),
        "avg_days_to_plus10": float(matches["future_days_to_plus10"].mean()) if matches["future_days_to_plus10"].notna().any() else math.nan,
        "avg_days_to_minus8": float(matches["future_days_to_minus8"].mean()) if matches["future_days_to_minus8"].notna().any() else math.nan,
        "pf_20d": pf,
        "max_gain_case": f"{max_gain.code}:{pd.Timestamp(max_gain.date).date()} {max_gain.future_return_20d:.1f}%",
        "max_loss_case": f"{max_loss.code}:{pd.Timestamp(max_loss.date).date()} {max_loss.future_return_20d:.1f}%",
        "similar_examples": ex,
    }
    row["expectancy_grade"] = expectancy_grade(count, pf, plus10, minus8, avg20)
    row["expectancy_comment"] = comment(row, current)
    return row


def dedup_matches(matches: pd.DataFrame, min_gap_days: int = 28) -> pd.DataFrame:
    """同一銘柄の近接日(既定28暦日≒20営業日)は最も類似度が高い1件だけ残す。

    連続する日は同一局面のほぼ重複サンプルであり、類似件数を水増しするため。
    """
    if matches.empty:
        return matches
    kept_dates: dict[str, list[pd.Timestamp]] = {}
    keep_idx: list[object] = []
    for idx, r in matches.iterrows():
        code = str(r["code"])
        d = pd.Timestamp(r["date"])
        if any(abs((d - k).days) < min_gap_days for k in kept_dates.get(code, [])):
            continue
        kept_dates.setdefault(code, []).append(d)
        keep_idx.append(idx)
    return matches.loc[keep_idx]


def compute_expectancy(today: pd.DataFrame, hist: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for current in today.itertuples(index=False):
        cur = pd.Series(current._asdict())
        # 自銘柄の過去は「最近上がっているか」の言い換えになりやすいため類似プールから除外する。
        hist_pool = hist[hist["code"].astype(str).ne(str(cur["code"]))]
        pool = hist_pool[
            hist_pool["timing_grade"].eq(cur["timing_grade"])
            & hist_pool["easy_trend_score"].between(float(cur["easy_trend_score"]) - 15, float(cur["easy_trend_score"]) + 15)
        ].copy()
        if pool.empty:
            pool = hist_pool[hist_pool["easy_trend_score"].between(float(cur["easy_trend_score"]) - 20, float(cur["easy_trend_score"]) + 20)].copy()
        pool = pool[
            (pool["easy_trend_score"].between(float(cur["easy_trend_score"]) - 12, float(cur["easy_trend_score"]) + 12))
            | (pool["v2_action"].eq(cur["v2_action"]))
            | (pool["theme"].eq(cur["theme"]))
        ].copy()
        if len(pool) > 12000:
            pool = pool.sort_values(["date", "value_avg20"], ascending=[False, False]).head(12000).copy()
        if pool.empty:
            rows.append({"code": cur["code"], "name": cur["name"], **summarize_matches(cur, pool)})
            continue
        pool["similarity_score"] = similarity(cur, pool)
        matches = pool[pool["similarity_score"] >= 60].sort_values("similarity_score", ascending=False)
        matches = dedup_matches(matches).head(200)
        out = {"code": cur["code"], "name": cur["name"]}
        out.update(summarize_matches(cur, matches))
        rows.append(out)
    return pd.DataFrame(rows)


def theme_expectancy(today_with_exp: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for theme in EXPECTANCY_THEMES:
        x = today_with_exp[today_with_exp["theme"].astype(str).str.contains(theme, regex=False, na=False)].copy()
        if x.empty:
            continue
        pf = profit_factor(x["avg_return_20d"].dropna())
        plus10 = x["plus10_rate"].mean()
        minus8 = x["minus8_rate"].mean()
        avg20 = x["avg_return_20d"].mean()
        grade = expectancy_grade(int(x["historical_match_count"].sum()), pf, plus10, minus8, avg20)
        rows.append(
            {
                "theme": theme,
                "current_strength": float(x["easy_trend_score"].mean()),
                "historical_avg_return_20d": float(avg20),
                "plus10_rate": float(plus10),
                "minus8_rate": float(minus8),
                "pf_20d": float(pf),
                "expectancy_grade": grade,
                "top_codes": ", ".join(
                    x.assign(_grade_rank=x["expectancy_grade"].map(grade_sort_key))
                    .sort_values(["_grade_rank", "pf_20d"], ascending=[True, False])["code"]
                    .astype(str)
                    .head(5)
                ),
            }
        )
    return pd.DataFrame(rows)


def fmt(v: object) -> str:
    if v == "" or pd.isna(v):
        return "-"
    return f"{float(v):.2f}"


def write_reports(latest: pd.Timestamp, today: pd.DataFrame, theme_df: pd.DataFrame) -> None:
    date_s = latest.date().isoformat()
    csv_path = OUT_DIR / f"easy_trend_historical_expectancy_{date_s}.csv"
    md_path = OUT_DIR / f"easy_trend_historical_expectancy_{date_s}.md"
    today.to_csv(csv_path, index=False, encoding="utf-8-sig")
    focus = today[today["code"].isin(FOCUS_CODES)].sort_values("easy_trend_score", ascending=False)
    top_ind = (
        today[(today["instrument_type"].eq("individual_stock")) & (today["expectancy_grade"].isin(["S", "A", "B"]))]
        .assign(_grade_rank=lambda d: d["expectancy_grade"].map(grade_sort_key))
        .sort_values(["_grade_rank", "pf_20d", "plus10_rate"], ascending=[True, False, False])
        .head(30)
        .drop(columns=["_grade_rank"])
    )
    rows = []
    for r in top_ind.itertuples(index=False):
        rows.append([r.code, r.name, r.final_grade, r.expectancy_grade, int(r.historical_match_count), pct(r.avg_return_20d), pct(r.plus10_rate), pct(r.minus8_rate), fmt(r.pf_20d), r.expectancy_comment])
    focus_rows = []
    for r in focus.itertuples(index=False):
        focus_rows.append([r.code, r.name, r.final_grade, r.expectancy_grade, int(r.historical_match_count), pct(r.avg_return_20d), pct(r.avg_return_40d), pct(r.win_rate_20d), pct(r.plus10_rate), pct(r.minus8_rate), fmt(r.pf_20d), r.expectancy_comment])
    theme_rows = []
    theme_sorted = theme_df.assign(_grade_rank=theme_df["expectancy_grade"].map(grade_sort_key)).sort_values(
        ["_grade_rank", "pf_20d"], ascending=[True, False]
    ) if not theme_df.empty else theme_df
    for r in theme_sorted.itertuples(index=False):
        theme_rows.append([r.theme, fmt(r.current_strength), pct(r.historical_avg_return_20d), pct(r.plus10_rate), pct(r.minus8_rate), fmt(r.pf_20d), r.expectancy_grade, r.top_codes])
    md = [
        f"# Easy Trend Historical Expectancy {date_s}",
        "",
        "## 注意事項",
        "- Expectancy Gradeは買い根拠ではなく参考情報。",
        "- 母集団は現在のTop2000構成に基づくため、生存者バイアス(look-ahead universe)を含む。上場廃止・圏外脱落銘柄は含まれない。",
        "- 自銘柄は類似プールから除外し、同一銘柄の近接日(約20営業日以内)は1件にデデュープ済み。それでもサンプルの独立性は保証されない。",
        "- 手数料・税・スリッページ・寄りギャップは未控除。",
        "- 分割/価格調整の影響期間はプールから除外済み。",
        "- TODO: ポイントインタイムのユニバース履歴(日次スナップショット)による再検証。",
        "",
        "## 期待値上位個別株",
        md_table(["code", "name", "final", "expectancy", "類似件数", "20d平均", "+10率", "-8率", "PF", "comment"], rows),
        "",
        "## 指定銘柄",
        md_table(["code", "name", "final", "expectancy", "類似件数", "20d平均", "40d平均", "勝率", "+10率", "-8率", "PF", "comment"], focus_rows),
        "",
        "## テーマ別期待値",
        md_table(["theme", "現在強さ", "過去類似20d平均", "+10率", "-8率", "PF", "expectancy", "top_codes"], theme_rows),
    ]
    md_path.write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"markdown: {md_path}")
    print(f"csv: {csv_path}")


def main() -> None:
    args = parse_args()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    daily = load_daily(args.daily)
    daily = daily[daily["date"] >= pd.Timestamp(args.start)].copy()
    features = add_future_outcomes(add_features(daily))
    latest = features["date"].max().normalize()
    hist, today = prepare_scored(features, latest, args)
    target_mask = (
        today["code"].isin(FOCUS_CODES)
        | today["final_grade"].isin(["S", "A", "B", "C"])
        | today["theme"].astype(str).str.contains("|".join(EXPECTANCY_THEMES), regex=True, na=False)
        | today["easy_trend_score"].ge(45)
    )
    targets = today[target_mask].sort_values("easy_trend_score", ascending=False).head(350).copy()
    expectancy = compute_expectancy(targets, hist)
    today_exp = today.merge(expectancy, on=["code", "name"], how="left")
    today_exp["expectancy_grade"] = today_exp["expectancy_grade"].fillna("X")
    today_exp["historical_match_count"] = today_exp["historical_match_count"].fillna(0).astype(int)
    today_exp["expectancy_comment"] = today_exp["expectancy_comment"].fillna("類似検索対象外。日次評価上位または指定銘柄ではない")
    theme_df = theme_expectancy(today_exp)
    write_reports(latest, today_exp, theme_df)
    print(f"latest_date: {latest.date().isoformat()}")
    print(f"today_rows: {len(today_exp)}")


if __name__ == "__main__":
    main()
