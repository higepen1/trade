#!/usr/bin/env python3
from __future__ import annotations

import argparse
import math
from pathlib import Path

import pandas as pd

from analyze_easy_trend_historical_expectancy import add_future_outcomes, expectancy_grade
from easy_trend_lib import (
    DEFAULT_DAILY,
    MONSTER_STOP_PCT,
    OUT_DIR,
    TREND_STOP_PCT,
    add_features,
    add_v2_filter_columns,
    apply_v2_filters,
    build_scored_frame,
    fixed_stop_lot,
    grade_sort_key,
    load_daily,
    md_table,
    pct,
    profit_factor,
    simulate_exit,
    yen,
)
from enhance_easy_trend_v2 import rough_candidates
from generate_today_easy_trend_evaluation import add_grades
from generate_today_easy_trend_aggressive import FOCUS_CODES, add_aggressive


EXIT_RULES = ["Exit A", "Trend Risk 12", "Trend Risk 15", "Trend Risk 20 Monster", "Trend Trail 12", "MA Trend Hold"]
SIZING = ["最大損失1万円", "最大損失2万円", "最大損失3万円", "100株固定"]
SIZING_MAX_LOSS = {"最大損失1万円": 10_000, "最大損失2万円": 20_000, "最大損失3万円": 30_000}

# サイジングは各出口ルールの損切り率と一致させる。Exit Aは固定損切りが無い比較用ルールのため8%を用いる。
RULE_STOP_PCT = {
    "Exit A": 0.08,
    "Trend Risk 12": 0.12,
    "Trend Risk 15": TREND_STOP_PCT,
    "Trend Risk 20 Monster": MONSTER_STOP_PCT,
    "Trend Trail 12": 0.12,
    "MA Trend Hold": TREND_STOP_PCT,
}


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Easy Trend Aggressive Exitを検証します。")
    p.add_argument("--daily", type=Path, default=DEFAULT_DAILY)
    p.add_argument("--start", default="2021-06-01")
    return p.parse_args()


def prepare(args: argparse.Namespace) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, pd.DataFrame]]:
    daily = load_daily(args.daily)
    daily = daily[daily["date"] >= pd.Timestamp(args.start)].copy()
    features = add_future_outcomes(add_features(daily))
    scored = build_scored_frame(rough_candidates(features))
    scored = apply_v2_filters(add_v2_filter_columns(scored))
    scored = add_grades(scored)
    # 分割/価格調整の影響期間はシグナル対象から除外する(価格系列が汚染されているため)。
    if "split_taint" in scored.columns:
        tainted = int(scored["split_taint"].fillna(False).sum())
        if tainted:
            print(f"exit_validation_split_taint_excluded={tainted}")
        scored = scored[~scored["split_taint"].fillna(False)].copy()
    scored = scored.sort_values(["date", "easy_trend_score"], ascending=[True, False]).reset_index(drop=True)
    by_code = {c: g.sort_values("date").reset_index(drop=True) for c, g in features.groupby("code", sort=False)}
    return features, scored, by_code


def core_aggressive_pool(scored: pd.DataFrame) -> pd.DataFrame:
    excluded_actions = ["excluded_inverse_etf", "leveraged_etf_watch", "special_watch", "avoid"]
    return scored[
        scored["instrument_type"].eq("individual_stock")
        & scored["risk_grade"].ne("Avoid")
        & (~scored["v2_action"].isin(excluded_actions))
        & scored["trend_grade"].isin(["S", "A"])
        & scored["easy_grade"].isin(["S", "A"])
        & scored["theme_grade"].isin(["S", "A"])
        & scored["future_return_20d"].notna()
    ].copy()


def first_theme(value: object) -> str:
    text = str(value)
    if text in {"", "-", "nan"}:
        return "-"
    return text.split(",")[0]


def add_prior_expectancy(pool: pd.DataFrame) -> pd.DataFrame:
    x = pool.sort_values("date").reset_index(drop=True).copy()
    x["theme_key"] = x["theme"].map(first_theme)
    rows = []
    for i, r in x.iterrows():
        past = x.iloc[:i]
        if past.empty:
            rows.append((0, "X", 0.0, 0.0, 0.0, 0.0))
            continue
        m = past[
            past["theme_key"].eq(r["theme_key"])
            & past["easy_trend_score"].between(float(r["easy_trend_score"]) - 15, float(r["easy_trend_score"]) + 15)
        ]
        if len(m) < 10:
            m = past[past["theme_key"].eq(r["theme_key"])]
        if len(m) < 10:
            m = past
        m = m.tail(200)
        ret = m["future_return_20d"].dropna()
        pf = profit_factor(ret)
        plus10 = float((m["future_mfe_20d"] >= 10).mean() * 100)
        minus8 = float((m["future_mae_20d"] <= -8).mean() * 100)
        avg20 = float(ret.mean()) if not ret.empty else 0.0
        eg = expectancy_grade(len(m), pf, plus10, minus8, avg20)
        rows.append((len(m), eg, pf, plus10, minus8, avg20))
    x[["prior_match_count", "prior_expectancy_grade", "prior_pf_20d", "prior_plus10_rate", "prior_minus8_rate", "prior_avg_return_20d"]] = pd.DataFrame(rows, index=x.index)
    return x


def grade_rank(g: object) -> int:
    return {"X": -1, "D": 0, "C": 1, "B": 2, "A": 3, "S": 4}.get(str(g), -1)


def aggressive_signals(scored: pd.DataFrame) -> pd.DataFrame:
    pool = add_prior_expectancy(core_aggressive_pool(scored))
    sigs = pool[
        pool["prior_expectancy_grade"].map(grade_rank).ge(grade_rank("B"))
        & (pool["prior_pf_20d"] >= 2.0)
        & (pool["prior_plus10_rate"] >= 60)
        & (pool["prior_avg_return_20d"] > 5)
    ].copy()
    # GradeはS > A > B ...の順に優先する(文字列辞書順だとAがSより先に選ばれてしまう)。
    sigs["prior_grade_rank"] = sigs["prior_expectancy_grade"].map(grade_sort_key)
    sigs = sigs.sort_values(["date", "prior_grade_rank", "prior_pf_20d", "easy_trend_score"], ascending=[True, True, False, False])
    return sigs.groupby("date", as_index=False).head(1).reset_index(drop=True)


def trade_template(sig: pd.Series, entry_row: pd.Series, exit_date: pd.Timestamp, exit_price: float, future: pd.DataFrame, exit_rule: str) -> dict[str, object]:
    entry = float(entry_row["open"])
    observed = future[future["date"] <= exit_date].copy()
    if observed.empty:
        observed = future.head(1).copy()
    return {
        "signal_date": pd.Timestamp(sig["date"]),
        "entry_date": pd.Timestamp(entry_row["date"]),
        "exit_date": exit_date,
        "code": str(sig["code"]),
        "name": str(sig["name"]),
        "score": int(sig["easy_trend_score"]),
        "exit_rule": exit_rule,
        "entry": entry,
        "exit": exit_price,
        "return_pct": (exit_price / entry - 1) * 100,
        "mfe_pct": (observed["high"].max() / entry - 1) * 100,
        "mae_pct": (observed["low"].min() / entry - 1) * 100,
        "hold_days": len(observed),
        "hit10": bool((observed["high"] >= entry * 1.10).any()),
        "hit20": bool((observed["high"] >= entry * 1.20).any()),
        "hit30": bool((observed["high"] >= entry * 1.30).any()),
        "hit_stop8": bool((observed["low"] <= entry * 0.92).any()),
        "hit_stop12": bool((observed["low"] <= entry * 0.88).any()),
        "hit_stop15": bool((observed["low"] <= entry * 0.85).any()),
    }


def simulate_custom(by_code: dict[str, pd.DataFrame], sig: pd.Series, exit_rule: str) -> dict[str, object] | None:
    g = by_code.get(str(sig["code"]))
    if g is None:
        return None
    locs = g.index[g["date"].eq(pd.Timestamp(sig["date"]))].tolist()
    if not locs or locs[0] + 1 >= len(g):
        return None
    idx = locs[0]
    entry_row = g.iloc[idx + 1]
    entry = float(entry_row["open"])
    if entry <= 0:
        return None
    if exit_rule == "Exit A":
        tr = simulate_exit(g, idx, "Exit A")
        if tr is None:
            return None
        out = tr.__dict__
        out["hit_stop12"] = False
        out["hit_stop15"] = False
        return out
    if exit_rule == "Trend Risk 20 Monster":
        if not (sig["trend_grade"] == "S" and sig["theme_grade"] == "S" and grade_rank(sig["prior_expectancy_grade"]) >= grade_rank("A") and float(sig["prior_pf_20d"]) >= 2.5):
            return None
        stop_pct, target_pct, max_days = 0.20, 0.30, 80
    elif exit_rule == "Trend Risk 12":
        stop_pct, target_pct, max_days = 0.12, 0.20, 40
    elif exit_rule == "Trend Risk 15":
        stop_pct, target_pct, max_days = 0.15, 0.25, 60
    elif exit_rule == "Trend Trail 12":
        stop_pct, target_pct, max_days = 0.12, None, 60
    elif exit_rule == "MA Trend Hold":
        stop_pct, target_pct, max_days = 0.15, None, 80
    else:
        raise ValueError(exit_rule)
    future = g.iloc[idx + 1 : idx + 1 + max_days].copy()
    if future.empty:
        return None
    exit_price = float(future.iloc[-1]["close"])
    exit_date = pd.Timestamp(future.iloc[-1]["date"])
    peak = entry
    breakeven = False
    ma25_break_streak = 0
    for r in future.itertuples(index=False):
        high = float(r.high)
        low = float(r.low)
        close = float(r.close)
        peak = max(peak, high)
        if low <= entry * (1 - stop_pct):
            exit_price = entry * (1 - stop_pct)
            exit_date = pd.Timestamp(r.date)
            break
        if target_pct is not None and high >= entry * (1 + target_pct):
            exit_price = entry * (1 + target_pct)
            exit_date = pd.Timestamp(r.date)
            break
        if exit_rule == "Trend Trail 12":
            if high >= entry * 1.10:
                breakeven = True
            if breakeven and low <= entry:
                exit_price = entry
                exit_date = pd.Timestamp(r.date)
                break
            if high >= entry * 1.20 and low <= peak * 0.90:
                exit_price = peak * 0.90
                exit_date = pd.Timestamp(r.date)
                break
        if exit_rule == "MA Trend Hold":
            ma25_break_streak = ma25_break_streak + 1 if pd.notna(r.ma25) and close < float(r.ma25) else 0
            if ma25_break_streak >= 2:
                exit_price = close
                exit_date = pd.Timestamp(r.date)
                break
            if low <= peak * 0.85:
                exit_price = peak * 0.85
                exit_date = pd.Timestamp(r.date)
                break
    return trade_template(sig, entry_row, exit_date, exit_price, future, exit_rule)


def trades_for(signals: pd.DataFrame, by_code: dict[str, pd.DataFrame], exit_rule: str) -> pd.DataFrame:
    active_until = pd.Timestamp.min
    rows = []
    for _, sig in signals.sort_values("date").iterrows():
        if active_until > pd.Timestamp(sig["date"]):
            continue
        tr = simulate_custom(by_code, sig, exit_rule)
        if tr is None:
            continue
        rows.append(tr)
        active_until = pd.Timestamp(tr["exit_date"])
    return pd.DataFrame(rows)


def apply_sizing(trades: pd.DataFrame, sizing: str, stop_pct: float) -> pd.DataFrame:
    """出口ルールの損切り率と同じ率で株数を計算する。

    以前は8%固定で株数を出していたため、-15%/-20%出口では名目の約2倍の実損になっていた。
    1株でも最大損失を超えるトレードは見送り(shares=0)として集計から除外する。
    """
    out = trades.copy()
    if out.empty:
        out["pnl_yen"] = []
        return out
    max_loss = SIZING_MAX_LOSS.get(sizing)
    if max_loss is not None:
        out["shares"] = (max_loss // (out["entry"] * stop_pct)).astype(int)
        out = out[out["shares"] >= 1].copy()
        if out.empty:
            out["pnl_yen"] = []
            return out
    else:
        out["shares"] = 100
    out["pnl_yen"] = (out["exit"] - out["entry"]) * out["shares"]
    return out


def max_dd(pnl: pd.Series) -> float:
    eq = pnl.cumsum()
    return float((eq - eq.cummax()).min()) if not pnl.empty else 0.0


def max_losses(pnl: pd.Series) -> int:
    cur = best = 0
    for v in pnl:
        if v < 0:
            cur += 1
            best = max(best, cur)
        else:
            cur = 0
    return best


def summary(trades: pd.DataFrame, sizing: str, stop_pct: float) -> dict[str, object]:
    x = apply_sizing(trades, sizing, stop_pct)
    if x.empty:
        return {"count": 0}
    pnl = x["pnl_yen"]
    return {
        "count": len(x),
        "avg_return_pct": x["return_pct"].mean(),
        "median_return_pct": x["return_pct"].median(),
        "win_rate_pct": (x["return_pct"] > 0).mean() * 100,
        "pf": profit_factor(pnl),
        "max_dd_yen": max_dd(pnl),
        "max_loss_yen": pnl.min(),
        "max_consecutive_losses": max_losses(pnl),
        "hit10_rate_pct": x["hit10"].mean() * 100,
        "hit20_rate_pct": x["hit20"].mean() * 100,
        "hit30_rate_pct": x["hit30"].mean() * 100,
        "hit_stop8_rate_pct": x["hit_stop8"].mean() * 100,
        "hit_stop12_rate_pct": x["hit_stop12"].mean() * 100,
        "hit_stop15_rate_pct": x["hit_stop15"].mean() * 100,
        "avg_mfe_pct": x["mfe_pct"].mean(),
        "avg_mae_pct": x["mae_pct"].mean(),
        "avg_hold_days": x["hold_days"].mean(),
        "best_trade": x.sort_values("pnl_yen", ascending=False).iloc[0]["code"],
        "worst_trade": x.sort_values("pnl_yen").iloc[0]["code"],
    }


def recovery_after_drawdown(signals: pd.DataFrame, by_code: dict[str, pd.DataFrame], threshold: float) -> dict[str, object]:
    rows = []
    for _, sig in signals.iterrows():
        g = by_code.get(str(sig["code"]))
        if g is None:
            continue
        locs = g.index[g["date"].eq(pd.Timestamp(sig["date"]))].tolist()
        if not locs or locs[0] + 1 >= len(g):
            continue
        entry = float(g.iloc[locs[0] + 1]["open"])
        future = g.iloc[locs[0] + 1 : locs[0] + 1 + 80]
        hit = future[future["low"] <= entry * (1 - threshold)]
        if hit.empty:
            continue
        after = future[future["date"] >= hit.iloc[0]["date"]]
        rows.append(
            {
                "code": sig["code"],
                "final_positive": float(future.iloc[-1]["close"]) > entry,
                "reached_plus10": bool((after["high"] >= entry * 1.10).any()),
                "reached_plus20": bool((after["high"] >= entry * 1.20).any()),
            }
        )
    df = pd.DataFrame(rows)
    if df.empty:
        return {"count": 0, "positive": 0, "plus10": 0, "plus20": 0}
    return {"count": len(df), "positive": df["final_positive"].mean() * 100, "plus10": df["reached_plus10"].mean() * 100, "plus20": df["reached_plus20"].mean() * 100}


def write_reports(signals: pd.DataFrame, trade_map: dict[str, pd.DataFrame], scored: pd.DataFrame, by_code: dict[str, pd.DataFrame]) -> None:
    rows = []
    stats_records = []
    for rule, trades in trade_map.items():
        for sizing in SIZING:
            st = summary(trades, sizing, RULE_STOP_PCT[rule])
            st.update({"exit_rule": rule, "sizing": sizing, "sizing_stop_pct": RULE_STOP_PCT[rule]})
            stats_records.append(st)
            rows.append(
                [
                    rule,
                    sizing,
                    st.get("count", 0),
                    pct(st.get("avg_return_pct", 0)),
                    pct(st.get("median_return_pct", 0)),
                    pct(st.get("win_rate_pct", 0)),
                    f"{st.get('pf', 0):.2f}" if st.get("pf", 0) != float("inf") else "inf",
                    yen(st.get("max_dd_yen", 0)),
                    yen(st.get("max_loss_yen", 0)),
                    st.get("max_consecutive_losses", 0),
                    pct(st.get("hit10_rate_pct", 0)),
                    pct(st.get("hit20_rate_pct", 0)),
                    pct(st.get("hit30_rate_pct", 0)),
                    pct(st.get("hit_stop8_rate_pct", 0)),
                    pct(st.get("hit_stop12_rate_pct", 0)),
                    pct(st.get("hit_stop15_rate_pct", 0)),
                    pct(st.get("avg_mfe_pct", 0)),
                    pct(st.get("avg_mae_pct", 0)),
                    f"{st.get('avg_hold_days', 0):.1f}",
                    st.get("best_trade", "-"),
                    st.get("worst_trade", "-"),
                ]
            )
    headers = ["出口", "ロット", "件数", "平均", "中央値", "勝率", "PF", "最大DD", "最大損失", "最大連敗", "+10", "+20", "+30", "-8", "-12", "-15", "平均MFE", "平均MAE", "平均保有", "最大利益", "最大損失銘柄"]
    md = [
        "# Easy Trend Aggressive Exit Validation",
        "",
        f"シグナル数: {len(signals)}",
        "",
        "※ 株数は各出口ルールの損切り率で計算(Trend Risk 15→15%、Monster→20%、Exit Aは比較用に8%)。ギャップスルーによる滑りは未考慮のため実損はこれより悪化し得る。",
        "※ サンプル数が少なく、現Top2000構成による生存者バイアスを含む。数値は参考情報であり、損切り幅の絶対的根拠にしないこと。",
        "※ 100株固定は禁止ルールの根拠として比較表示のみ。",
        "",
        md_table(headers, rows),
    ]
    (OUT_DIR / "easy_trend_aggressive_exit_validation.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    pd.DataFrame(stats_records).to_csv(OUT_DIR / "easy_trend_aggressive_exit_validation.csv", index=False, encoding="utf-8-sig")

    dd_rows = []
    for width in [0.08, 0.10, 0.12, 0.15, 0.20]:
        rec = recovery_after_drawdown(signals, by_code, width)
        dd_rows.append([f"-{int(width * 100)}%", rec["count"], pct(rec["positive"]), pct(rec["plus10"]), pct(rec["plus20"])])
    (OUT_DIR / "easy_trend_recovery_after_drawdown.md").write_text(
        "# Recovery After Drawdown\n\n"
        "シグナル後80営業日以内に各ドローダウンへ到達したケースを対象に、その後の復活率を集計。\n\n"
        + md_table(["到達DD", "件数", "最終プラス", "+10復活", "+20復活"], dd_rows)
        + "\n",
        encoding="utf-8",
    )


def today_reports() -> None:
    latest = pd.read_csv(DEFAULT_DAILY, usecols=["date"], parse_dates=["date"])["date"].max().normalize()
    src = OUT_DIR / f"today_easy_trend_aggressive_{latest.date().isoformat()}.csv"
    if not src.exists():
        return
    df = pd.read_csv(src, dtype={"code": str})
    # ロットは出口ルールの損切り率と一致させる(Monster 20% / それ以外 15%)。
    stops = df["aggressive_action"].map(lambda a: MONSTER_STOP_PCT if str(a) == "monster_buy_candidate" else TREND_STOP_PCT)
    for max_loss in [10_000, 20_000, 30_000]:
        lots = []
        for close, stop in zip(df["close"], stops):
            lot, _, _ = fixed_stop_lot(close, max_loss, float(stop))
            lots.append(lot)
        df[f"recommended_lot_{max_loss//1000}k"] = lots
    buy = df[df["aggressive_action"].isin(["aggressive_buy_candidate", "monster_buy_candidate"])]
    monster = df[df["aggressive_action"].eq("monster_buy_candidate")]
    risky = df[df["aggressive_grade"].isin(["S", "A", "B"])].copy()
    high_recovery = df[(df["minus8_rate"] >= 50) & (df["expectancy_grade"].isin(["S", "A", "B"]))].copy()
    df.to_csv(OUT_DIR / f"today_easy_trend_aggressive_candidates_{latest.date().isoformat()}.csv", index=False, encoding="utf-8-sig")

    def table(x: pd.DataFrame) -> str:
        rows = []
        for r in x.head(30).itertuples(index=False):
            rows.append([r.code, r.name, r.aggressive_grade, r.aggressive_action, pct(r.avg_return_20d), pct(r.plus10_rate), pct(r.minus8_rate), f"{r.pf_20d:.2f}", getattr(r, "recommended_lot_10k", "-"), getattr(r, "recommended_lot_20k", "-"), getattr(r, "recommended_lot_30k", "-")])
        return md_table(["code", "name", "agg", "action", "20d", "+10", "-8", "PF", "lot10k", "lot20k", "lot30k"], rows) if rows else "該当なし"

    md = [
        f"# Today Easy Trend Aggressive Candidates {latest.date().isoformat()}",
        "",
        "## Aggressive Buy Candidate",
        table(buy),
        "",
        "## Monster Trend Candidate",
        table(monster),
        "",
        "## 高リスク許容なら狙える候補",
        table(risky),
        "",
        "## -8%到達率は高いが、過去類似期待値が高い候補",
        table(high_recovery),
    ]
    (OUT_DIR / f"today_easy_trend_aggressive_candidates_{latest.date().isoformat()}.md").write_text("\n".join(md) + "\n", encoding="utf-8")


def main() -> None:
    args = parse_args()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    _, scored, by_code = prepare(args)
    signals = aggressive_signals(scored)
    trade_map = {rule: trades_for(signals, by_code, rule) for rule in EXIT_RULES}
    write_reports(signals, trade_map, scored, by_code)
    today_reports()
    print(f"signals={len(signals)}")
    print("wrote aggressive exit validation")


if __name__ == "__main__":
    main()
