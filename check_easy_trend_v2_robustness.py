#!/usr/bin/env python3
from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

from easy_trend_lib import (
    DEFAULT_DAILY,
    OUT_DIR,
    add_features,
    add_v2_filter_columns,
    apply_sizing,
    apply_v2_filters,
    build_scored_frame,
    load_daily,
    md_table,
    pct,
    profit_factor,
    simulate_exit,
    summarize_trades,
    yen,
)
from enhance_easy_trend_v2 import LOSS_TARGET_CODES, rough_candidates


FOCUS_CODES = ["285A", "5803", "5801", "5016", "6976", "6227"]
PRIORITY_THEMES = ["半導体", "AI", "電線", "データセンター"]


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Easy Trend Bot v2 の堅牢性を検証します。")
    p.add_argument("--daily", type=Path, default=DEFAULT_DAILY)
    p.add_argument("--start", default="2021-06-01")
    return p.parse_args()


def prepare(daily_path: Path, start: str) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, pd.DataFrame]]:
    daily = load_daily(daily_path)
    daily = daily[daily["date"] >= pd.Timestamp(start)].copy()
    features = add_features(daily)
    rough = rough_candidates(features)
    scored = build_scored_frame(rough)
    scored = add_v2_filter_columns(scored)
    scored = apply_v2_filters(scored, "overheat")
    scored = scored.sort_values(["date", "easy_trend_score", "trend_strength", "money_flow_score"], ascending=[True, False, False, False]).reset_index(drop=True)
    codes = set(scored["code"].astype(str))
    by_code = {
        c: g.sort_values("date").reset_index(drop=True)
        for c, g in features[features["code"].astype(str).isin(codes)].groupby("code", sort=False)
    }
    return features, scored, by_code


def eligible_base(scored: pd.DataFrame) -> pd.DataFrame:
    return scored[
        scored["v2_action"].isin(["buy_candidate", "strong_watch"])
        & (scored["easy_trend_score"] >= 70)
        & (scored["value_avg20"] >= 50_000_000)
        & (~scored["bad_price_adjustment"].fillna(False))
    ].copy()


def pick_signals(scored: pd.DataFrame, method: str) -> pd.DataFrame:
    x = eligible_base(scored)
    if method == "overall_top":
        pass
    elif method == "exclude_etf_top":
        x = x[~x["instrument_type"].isin(["theme_etf", "leveraged_etf", "inverse_etf"])]
    elif method == "individual_top":
        x = x[x["instrument_type"].eq("individual_stock")]
    elif method == "core_theme_top":
        x = x[x["theme"].astype(str).ne("-")]
    elif method == "priority_theme_top":
        pat = "|".join(PRIORITY_THEMES)
        x = x[x["theme"].astype(str).str.contains(pat, regex=True, na=False)]
    else:
        raise ValueError(method)
    x = x.sort_values(["date", "easy_trend_score", "trend_strength", "money_flow_score"], ascending=[True, False, False, False])
    return x.groupby("date", as_index=False).head(1).reset_index(drop=True)


def trade_records(by_code: dict[str, pd.DataFrame], signals: pd.DataFrame, exit_rule: str) -> pd.DataFrame:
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
        item["signal_v2_action"] = sig.v2_action
        item["instrument_type"] = sig.instrument_type
        item["theme"] = sig.theme
        rows.append(item)
        active_until = trade.exit_date
    return pd.DataFrame(rows)


def trade_records_hybrid_a_ma25(by_code: dict[str, pd.DataFrame], signals: pd.DataFrame) -> pd.DataFrame:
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
        if not locs or locs[0] + 1 >= len(g):
            continue
        idx = locs[0]
        entry_row = g.iloc[idx + 1]
        entry = float(entry_row["open"])
        future = g.iloc[idx + 1 : idx + 1 + 40].copy()
        if future.empty or entry <= 0:
            continue
        exit_price = float(future.iloc[-1]["close"])
        exit_date = pd.Timestamp(future.iloc[-1]["date"])
        breakeven_on = False
        for r in future.itertuples(index=False):
            if float(r.high) >= entry * 1.10:
                breakeven_on = True
            if breakeven_on and float(r.low) <= entry:
                exit_price = entry
                exit_date = pd.Timestamp(r.date)
                break
            if pd.notna(r.ma25) and float(r.close) < float(r.ma25):
                exit_price = float(r.close)
                exit_date = pd.Timestamp(r.date)
                break
        rows.append(
            {
                "signal_date": sig_date,
                "entry_date": pd.Timestamp(entry_row["date"]),
                "exit_date": exit_date,
                "code": str(sig.code),
                "name": str(sig.name),
                "score": int(sig.easy_trend_score),
                "exit_rule": "Exit A + 25日線割れ",
                "entry": entry,
                "exit": exit_price,
                "return_pct": (exit_price / entry - 1) * 100,
                "mfe_pct": (future["high"].max() / entry - 1) * 100,
                "mae_pct": (future["low"].min() / entry - 1) * 100,
                "hold_days": max(1, (future["date"] <= exit_date).sum()),
                "hit10": bool((future["high"] >= entry * 1.10).any()),
                "hit20": bool((future["high"] >= entry * 1.20).any()),
                "hit30": bool((future["high"] >= entry * 1.30).any()),
                "hit50": bool((future["high"] >= entry * 1.50).any()),
                "hit_stop8": bool((future["low"] <= entry * 0.92).any()),
            }
        )
        active_until = exit_date
    return pd.DataFrame(rows)


def sized_summary(trades: pd.DataFrame, sizing: str = "最大損失5,000円") -> dict[str, object]:
    sized = apply_sizing(trades, sizing) if not trades.empty else trades.assign(pnl_yen=[])
    return summarize_trades(sized, sizing)


def summary_row(label: str, trades: pd.DataFrame, sizing: str = "最大損失5,000円") -> list[object]:
    st = sized_summary(trades, sizing)
    return [
        label,
        int(st["count"]),
        pct(st["avg_return_pct"]),
        pct(st["median_return_pct"]),
        pct(st["win_rate_pct"]),
        "inf" if st["pf"] == float("inf") else f"{st['pf']:.2f}",
        yen(st["max_dd_yen"]),
        yen(st["max_loss_yen"]),
        int(st["max_consecutive_losses"]),
        pct(st.get("stop8_rate_pct", 0)),
        pct(st.get("hit10_rate_pct", 0)),
        pct(st.get("avg_mfe_pct", 0)),
        pct(st.get("avg_mae_pct", 0)),
    ]


def year_performance(trades: pd.DataFrame) -> str:
    rows = []
    for year in range(2021, 2027):
        g = trades[pd.to_datetime(trades["entry_date"]).dt.year.eq(year)] if not trades.empty else pd.DataFrame()
        if g.empty:
            rows.append([year, 0, "-", "-", "-", "-", "-", "-", "-", "-"])
            continue
        sized = apply_sizing(g, "最大損失5,000円")
        st = summarize_trades(sized, "最大損失5,000円")
        rows.append([year, int(st["count"]), pct(st["avg_return_pct"]), pct(st["median_return_pct"]), pct(st["win_rate_pct"]), f"{st['pf']:.2f}", yen(st["max_dd_yen"]), pct(st["stop8_rate_pct"]), pct(st["hit10_rate_pct"])])
    return md_table(["年", "件数", "平均", "中央値", "勝率", "PF", "最大DD", "-8到達", "+10到達"], rows)


def period_performance(trades: pd.DataFrame) -> str:
    periods = [("2021-2026", 2021), ("2023-2026", 2023), ("2024-2026", 2024), ("2025-2026", 2025), ("2026のみ", 2026)]
    rows = []
    years = pd.to_datetime(trades["entry_date"]).dt.year if not trades.empty else pd.Series(dtype=int)
    for label, start in periods:
        g = trades[years.ge(start)] if label != "2026のみ" else trades[years.eq(2026)]
        rows.append(summary_row(label, g)[:9] + [summary_row(label, g)[9], summary_row(label, g)[10]])
    return md_table(["期間", "件数", "平均", "中央値", "勝率", "PF", "最大DD", "最大損失", "最大連敗", "-8到達", "+10到達"], rows)


def signal_frequency(scored: pd.DataFrame, signals: pd.DataFrame) -> tuple[str, str, str]:
    candidates = scored[scored["v2_action"].eq("buy_candidate")].copy()
    if candidates.empty:
        candidate_text = "該当なし"
        wait_text = "該当なし"
    else:
        candidates["month"] = pd.to_datetime(candidates["date"]).dt.to_period("M").astype(str)
        candidates["year"] = pd.to_datetime(candidates["date"]).dt.year
        monthly = candidates.groupby("month").size()
        yearly = candidates.groupby("year").size()
        rows = [[m, int(c)] for m, c in monthly.items()]
        yearly_rows = [[y, int(c)] for y, c in yearly.items()]
        dates = sorted(pd.to_datetime(candidates["date"]).dt.normalize().unique())
        waits = []
        prev = pd.Timestamp(dates[0])
        for d in dates[1:]:
            waits.append((pd.Timestamp(d) - prev).days)
            prev = pd.Timestamp(d)
        wait_text = md_table(
            ["項目", "日数"],
            [
                ["平均待機日数", f"{sum(waits) / len(waits):.1f}" if waits else "0.0"],
                ["最大待機日数", max(waits) if waits else 0],
            ],
        )
        candidate_text = md_table(["月", "buy_candidate数"], rows) + "\n\n## 年間buy_candidate数\n" + md_table(["年", "buy_candidate数"], yearly_rows)

    if signals.empty:
        return candidate_text, wait_text, "該当なし"
    x = signals.copy()
    x["month"] = pd.to_datetime(x["date"]).dt.to_period("M").astype(str)
    x["year"] = pd.to_datetime(x["date"]).dt.year
    selected_monthly = x.groupby("month").size()
    selected_yearly = x.groupby("year").size()
    selected_text = md_table(["月", "選定候補日数"], [[m, int(c)] for m, c in selected_monthly.items()])
    selected_text += "\n\n## 年間選定候補日数\n" + md_table(["年", "選定候補日数"], [[y, int(c)] for y, c in selected_yearly.items()])
    return candidate_text, wait_text, selected_text


def legacy_signal_frequency(signals: pd.DataFrame) -> tuple[str, str]:
    if signals.empty:
        return "該当なし", "該当なし"
    x = signals.copy()
    x["month"] = pd.to_datetime(x["date"]).dt.to_period("M").astype(str)
    x["year"] = pd.to_datetime(x["date"]).dt.year
    monthly = x.groupby("month").size()
    yearly = x.groupby("year").size()
    rows = [[m, int(c)] for m, c in monthly.items()]
    yearly_rows = [[y, int(c)] for y, c in yearly.items()]
    dates = sorted(pd.to_datetime(x["date"]).dt.normalize().unique())
    waits = []
    prev = pd.Timestamp("2021-06-01")
    for d in dates:
        waits.append((pd.Timestamp(d) - prev).days)
        prev = pd.Timestamp(d)
    wait_text = md_table(
        ["項目", "日数"],
        [
            ["平均待機日数", f"{sum(waits) / len(waits):.1f}" if waits else "-"],
            ["最大待機日数", max(waits) if waits else "-"],
        ],
    )
    return md_table(["月", "候補数"], rows) + "\n\n## 年間候補数\n" + md_table(["年", "候補数"], yearly_rows), wait_text


def focus_detection(scored: pd.DataFrame) -> str:
    rows = []
    for code in FOCUS_CODES:
        g = scored[scored["code"].eq(code)].sort_values("date")
        if g.empty:
            rows.append([code, "-", "no data", "-", "-", "-", "-"])
            continue
        first70 = g[g["easy_trend_score"].ge(70)]
        first80 = g[g["easy_trend_score"].ge(80)]
        best = g.loc[g["easy_trend_score"].idxmax()]
        rows.append(
            [
                code,
                best["name"],
                "yes" if not first70.empty else "no",
                first70.iloc[0]["date"].date().isoformat() if not first70.empty else "-",
                first80.iloc[0]["date"].date().isoformat() if not first80.empty else "-",
                int(best["easy_trend_score"]),
                best["v2_action"],
            ]
        )
    return md_table(["code", "name", "70点検出", "初回70点日", "初回80点日", "最高点", "最高点時分類"], rows)


def main() -> None:
    args = parse_args()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    features, scored, by_code = prepare(args.daily, args.start)
    signals = pick_signals(scored, "overall_top")
    exit_a = trade_records(by_code, signals, "Exit A")
    exit_c = trade_records(by_code, signals, "Exit C")
    exit_a_ma25 = trade_records_hybrid_a_ma25(by_code, signals)

    robustness_md = [
        "# Easy Trend v2 Robustness Check",
        "",
        "主軸: v2売買推奨ルール（インバース除外、レバETF別枠、急騰過熱は押し目待ち） / 全体最上位 / Exit A / 最大損失5,000円。",
        "",
        "## 年別成績",
        year_performance(exit_a),
        "",
        "## Exit再比較",
        md_table(
            ["出口", "件数", "平均", "中央値", "勝率", "PF", "最大DD", "最大損失", "最大連敗", "-8到達", "+10到達", "平均MFE", "平均MAE"],
            [
                summary_row("Exit A", exit_a),
                summary_row("Exit C", exit_c),
                summary_row("Exit A + 25日線割れ", exit_a_ma25),
                summary_row("+10%到達後に建値撤退", exit_a),
            ],
        ),
        "",
        "## 主要大化け候補の検出タイミング",
        focus_detection(scored),
    ]
    (OUT_DIR / "easy_trend_v2_robustness_check.md").write_text("\n".join(robustness_md) + "\n", encoding="utf-8")

    period_md = ["# Easy Trend v2 Period Performance", "", period_performance(exit_a)]
    (OUT_DIR / "easy_trend_v2_period_performance.md").write_text("\n".join(period_md) + "\n", encoding="utf-8")

    monthly, waits, selected = signal_frequency(scored, signals)
    freq_md = ["# Easy Trend v2 Signal Frequency", "", "## 月別buy_candidate発生回数", monthly, "", "## 待機日数", waits, "", "## 参考: 日次選定候補数", selected]
    (OUT_DIR / "easy_trend_v2_signal_frequency.md").write_text("\n".join(freq_md) + "\n", encoding="utf-8")

    methods = [
        ("overall_top", "全体最上位のみ"),
        ("exclude_etf_top", "ETF除外後の最上位のみ"),
        ("individual_top", "個別株最上位のみ"),
        ("core_theme_top", "テーマ本命最上位のみ"),
        ("priority_theme_top", "半導体/AI/電線/データセンター優先"),
    ]
    rows = []
    detail_rows = []
    for key, label in methods:
        sig = pick_signals(scored, key)
        tr = trade_records(by_code, sig, "Exit A")
        rows.append(summary_row(label, tr))
        detail_rows.append([label, len(sig), ", ".join(sig["code"].astype(str).head(10).tolist())])
    ranking_md = [
        "# Easy Trend v2 Ranking Method Comparison",
        "",
        "## 成績比較（Exit A / 最大損失5,000円）",
        md_table(["方式", "件数", "平均", "中央値", "勝率", "PF", "最大DD", "最大損失", "最大連敗", "-8到達", "+10到達", "平均MFE", "平均MAE"], rows),
        "",
        "## シグナル数と先頭サンプル",
        md_table(["方式", "シグナル候補日数", "先頭10コード"], detail_rows),
    ]
    (OUT_DIR / "easy_trend_v2_ranking_method_comparison.md").write_text("\n".join(ranking_md) + "\n", encoding="utf-8")

    print(f"signals={len(signals)} trades_exit_a={len(exit_a)}")
    print("wrote robustness reports")


if __name__ == "__main__":
    main()
