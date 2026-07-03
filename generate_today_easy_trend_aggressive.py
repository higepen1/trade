#!/usr/bin/env python3
from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

from easy_trend_lib import (
    DEFAULT_DAILY,
    MONSTER_STOP_PCT,
    OUT_DIR,
    RISK_TIER_LOSSES,
    TREND_STOP_PCT,
    current_risk_tier,
    fixed_stop_lot,
    grade_sort_key,
    md_table,
    num,
    pct,
)
from generate_today_easy_trend_evaluation import main as generate_evaluation


FOCUS_CODES = ["285A", "8035", "5016", "4062", "6857", "6146", "5803", "5801"]
FORWARD_LOG = Path("data/forward_tracking/forward_log.csv")

OUTPUT_COLUMNS = [
    "code",
    "name",
    "close",
    "aggressive_grade",
    "aggressive_action",
    "aggressive_reason",
    "aggressive_lot_10k",
    "aggressive_lot_20k",
    "final_grade",
    "trend_grade",
    "easy_grade",
    "timing_grade",
    "theme_grade",
    "risk_grade",
    "expectancy_grade",
    "easy_trend_score",
    "avg_return_20d",
    "plus10_rate",
    "minus8_rate",
    "pf_20d",
    "ma25_deviation_pct",
    "theme",
    "one_line_judgement",
    "expectancy_comment",
]


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Easy Trend Bot v2 Aggressive Modeの日次評価を出力します。")
    p.add_argument("--daily", type=Path, default=DEFAULT_DAILY)
    return p.parse_args()


def ensure_evaluation() -> tuple[pd.Timestamp, pd.DataFrame]:
    latest = pd.read_csv(DEFAULT_DAILY, usecols=["date"], parse_dates=["date"])["date"].max().normalize()
    path = OUT_DIR / f"today_easy_trend_evaluation_{latest.date().isoformat()}.csv"
    if not path.exists():
        generate_evaluation()
    df = pd.read_csv(path, dtype={"code": str})
    return latest, df


def grade_rank(g: object) -> int:
    return {"X": -1, "D": 0, "C": 1, "B": 2, "A": 3, "S": 4}.get(str(g), -1)


def is_excluded(row: pd.Series) -> bool:
    return (
        row.get("instrument_type") != "individual_stock"
        or row.get("risk_grade") == "Avoid"
        or row.get("action") in ["excluded_inverse_etf", "leveraged_etf_watch", "special_watch", "avoid"]
        or row.get("v2_action") in ["excluded_inverse_etf", "leveraged_etf_watch", "special_watch", "avoid"]
    )


def base_conditions(row: pd.Series) -> bool:
    return (
        row.get("instrument_type") == "individual_stock"
        and row.get("risk_grade") != "Avoid"
        and row.get("v2_action") not in ["excluded_inverse_etf", "leveraged_etf_watch", "special_watch", "avoid"]
        and row.get("trend_grade") in ["S", "A"]
        and row.get("easy_grade") in ["S", "A"]
        and row.get("theme_grade") in ["S", "A"]
        and grade_rank(row.get("expectancy_grade")) >= grade_rank("B")
        and pd.to_numeric(row.get("pf_20d"), errors="coerce") >= 2.0
        and pd.to_numeric(row.get("plus10_rate"), errors="coerce") >= 60
        and pd.to_numeric(row.get("avg_return_20d"), errors="coerce") > 5
    )


def aggressive_grade(row: pd.Series) -> str:
    if is_excluded(row):
        return "X"
    if not base_conditions(row):
        if grade_rank(row.get("expectancy_grade")) >= grade_rank("B") and row.get("trend_grade") in ["S", "A"]:
            return "C"
        return "X"
    if (
        row.get("trend_grade") in ["S", "A"]
        and row.get("easy_grade") in ["S", "A"]
        and row.get("theme_grade") in ["S", "A"]
        and grade_rank(row.get("expectancy_grade")) >= grade_rank("A")
        and float(row.get("pf_20d", 0)) >= 2.5
        and float(row.get("plus10_rate", 0)) >= 65
    ):
        return "S"
    if (
        row.get("trend_grade") in ["S", "A"]
        and row.get("easy_grade") in ["S", "A"]
        and grade_rank(row.get("expectancy_grade")) >= grade_rank("B")
        and float(row.get("pf_20d", 0)) >= 2.0
        and float(row.get("plus10_rate", 0)) >= 60
    ):
        return "A"
    if row.get("timing_grade") == "C" or float(row.get("ma25_deviation_pct", 0)) >= 25:
        return "B"
    return "C"


def monster_conditions(row: pd.Series) -> bool:
    """Monster条件。Aggressive基礎条件を満たした買い候補にのみ追加適用する。"""
    return (
        row.get("trend_grade") == "S"
        and row.get("theme_grade") == "S"
        and grade_rank(row.get("expectancy_grade")) >= grade_rank("A")
        and float(row.get("pf_20d", 0)) >= 2.5
        and float(row.get("plus10_rate", 0)) >= 65
    )


def aggressive_action(row: pd.Series) -> str:
    g = row["aggressive_grade"]
    if g == "X":
        return "exclude"
    if g in ["S", "A"] and row.get("timing_grade") in ["S", "A", "B"] and float(row.get("ma25_deviation_pct", 0)) < 25:
        # Monsterはaggressive_buy_candidate条件(=基礎条件込み)の部分集合。
        if monster_conditions(row):
            return "monster_buy_candidate"
        return "aggressive_buy_candidate"
    if g in ["S", "A", "B"]:
        return "aggressive_watch"
    return "aggressive_no_trade"


BUY_ACTIONS = ["monster_buy_candidate", "aggressive_buy_candidate"]


def reason(row: pd.Series) -> str:
    if row["aggressive_grade"] == "X":
        return "Aggressive条件未達または除外対象"
    parts = [
        f"Trend {row['trend_grade']}",
        f"Easy {row['easy_grade']}",
        f"Theme {row['theme_grade']}",
        f"Expectancy {row['expectancy_grade']}",
        f"PF {float(row.get('pf_20d', 0)):.2f}",
        f"+10率 {float(row.get('plus10_rate', 0)):.1f}%",
        f"-8率 {float(row.get('minus8_rate', 0)):.1f}%は許容表示",
    ]
    if float(row.get("ma25_deviation_pct", 0)) >= 25:
        parts.append("25日線乖離が高くaggressive_watch")
    return "、".join(parts)


def add_aggressive(df: pd.DataFrame, risk_tier: int = 0) -> pd.DataFrame:
    out = df.copy()
    if "v2_action" not in out.columns:
        out["v2_action"] = out["action"]
    out["pf_20d"] = pd.to_numeric(out["pf_20d"], errors="coerce").fillna(0)
    out["plus10_rate"] = pd.to_numeric(out["plus10_rate"], errors="coerce").fillna(0)
    out["avg_return_20d"] = pd.to_numeric(out["avg_return_20d"], errors="coerce").fillna(0)
    out["minus8_rate"] = pd.to_numeric(out["minus8_rate"], errors="coerce").fillna(0)
    out["ma25_deviation_pct"] = pd.to_numeric(out.get("ma25_deviation_pct", 0), errors="coerce").fillna(0)
    out["aggressive_grade"] = out.apply(aggressive_grade, axis=1)
    out["aggressive_action"] = out.apply(aggressive_action, axis=1)
    out["aggressive_reason"] = out.apply(reason, axis=1)
    # ロットは出口ルールの損切り率と完全一致させる(Monster 20% / それ以外 15%)。
    losses = RISK_TIER_LOSSES.get(risk_tier, RISK_TIER_LOSSES[0])

    def lot_for(row: pd.Series, max_loss: int) -> str:
        stop = MONSTER_STOP_PCT if row["aggressive_action"] == "monster_buy_candidate" else TREND_STOP_PCT
        label, _, _ = fixed_stop_lot(row.get("close"), max_loss, stop)
        return label

    out["aggressive_lot_10k"] = out.apply(lambda r: lot_for(r, losses["normal"]), axis=1)
    out["aggressive_lot_20k"] = out.apply(lambda r: lot_for(r, losses["main"]), axis=1)
    return out


def table(df: pd.DataFrame, limit: int = 30) -> str:
    rows = []
    for r in df.head(limit).itertuples(index=False):
        rows.append(
            [
                r.code,
                r.name,
                num(r.close),
                r.aggressive_grade,
                r.aggressive_action,
                r.trend_grade,
                r.easy_grade,
                r.theme_grade,
                r.expectancy_grade,
                pct(r.avg_return_20d),
                pct(r.plus10_rate),
                pct(r.minus8_rate),
                f"{r.pf_20d:.2f}",
                pct(r.ma25_deviation_pct),
                r.aggressive_lot_10k,
                r.aggressive_reason,
            ]
        )
    return md_table(["code", "name", "close", "aggG", "action", "trend", "easy", "theme", "exp", "20d", "+10", "-8", "PF", "25乖離", "lot10k", "reason"], rows) if rows else "該当なし"


def write_rule() -> None:
    (OUT_DIR / "easy_trend_aggressive_rule.md").write_text(
        "\n".join(
            [
                "# Easy Trend Aggressive Mode Rule",
                "",
                "強トレンドに乗るための高リスク高期待値モード。-8%到達率は除外条件にせず、+10%到達率、PF、平均リターンを優先する。",
                "",
                "## 候補条件",
                "- individual_stockのみ",
                "- Risk Grade が Avoid ではない",
                "- インバースETF、レバETF、special_watch、avoid は除外",
                "- Trend Grade S/A",
                "- Easy Grade S/A",
                "- Theme Grade S/A",
                "- Expectancy Grade B以上",
                "- PF 2.0以上",
                "- +10%到達率 60%以上",
                "- 20日平均リターン +5%以上",
                "- -8%到達率は表示のみ",
                "",
                "## Action",
                "- monster_buy_candidate: 買い候補条件に加え Trend S / Theme S / Expectancy A以上 / PF 2.5以上 / +10%到達率65%以上",
                "- aggressive_buy_candidate: 押し目または再加速で買える位置",
                "- aggressive_watch: 条件は強いが過熱・乖離が大きい",
                "- aggressive_no_trade: 期待値はあるが難しい",
                "- exclude: 除外",
                "- MonsterはAggressive基礎条件+買い位置を満たした銘柄の部分集合。条件不足の銘柄がMonster扱いになることはない",
                "",
                "## Lot",
                "- aggressive_lot_10k: 最大損失1万円想定",
                "- aggressive_lot_20k: 最大損失2万円想定",
                "- 株数 = 最大損失額 ÷ (買値 × 損切り率)。損切り率は出口ルールと同一(通常15% / Monster20%)",
                "- 単元未満株前提。1株でも最大損失額を超える場合は見送り",
                "- 100株固定は禁止",
                "",
                "## 注意",
                "- Expectancy Gradeは買い根拠ではなく参考情報。現Top2000構成に基づく生存者バイアスを含む",
            ]
        )
        + "\n",
        encoding="utf-8",
    )


def main() -> None:
    args = parse_args()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    latest, base = ensure_evaluation()
    risk_tier, risk_reason = current_risk_tier(FORWARD_LOG)
    df = add_aggressive(base, risk_tier)
    date_s = latest.date().isoformat()
    csv_path = OUT_DIR / f"today_easy_trend_aggressive_{date_s}.csv"
    md_path = OUT_DIR / f"today_easy_trend_aggressive_{date_s}.md"
    df[OUTPUT_COLUMNS].to_csv(csv_path, index=False, encoding="utf-8-sig")

    # Gradeはgrade_sort_keyで数値化してからソートする(S > A > B > C > D > X)。
    df["aggressive_grade_rank"] = df["aggressive_grade"].map(grade_sort_key)
    buy = df[df["aggressive_action"].isin(BUY_ACTIONS)].sort_values(["aggressive_grade_rank", "pf_20d"], ascending=[True, False])
    monster = df[df["aggressive_action"].eq("monster_buy_candidate")].sort_values("pf_20d", ascending=False)
    watch = df[df["aggressive_action"].eq("aggressive_watch")].sort_values(["aggressive_grade_rank", "pf_20d"], ascending=[True, False])
    high_vol = df[(df["aggressive_grade"].isin(["S", "A", "B", "C"])) & (df["minus8_rate"] >= 45)].sort_values(["pf_20d", "plus10_rate"], ascending=False)
    normal_cannot = df[(~df["final_grade"].isin(["S", "A"])) & (df["aggressive_grade"].isin(["S", "A", "B"]))].sort_values(["aggressive_grade_rank", "pf_20d"], ascending=[True, False])
    focus = df[df["code"].isin(FOCUS_CODES)].sort_values("easy_trend_score", ascending=False)

    md = [
        f"# Easy Trend Aggressive Mode {date_s}",
        "",
        f"リスクTier: {risk_tier}({risk_reason})",
        "",
        "※ ロットは損切り率(通常-15% / Monster-20%)基準・単元未満株前提。Expectancy/PFは参考情報(生存者バイアス等で上振れの可能性)。",
        "",
        "## 今日のAggressive実弾候補",
        table(buy, 30),
        "",
        "## 今日のMonster Trend Candidate",
        table(monster, 10),
        "",
        "## 今日のAggressive監視候補",
        table(watch, 40),
        "",
        "## 今日の高ボラ本命候補",
        table(high_vol, 40),
        "",
        "## 通常モードでは買えないがAggressiveなら狙える銘柄",
        table(normal_cannot, 40),
        "",
        "## 指定銘柄のAggressive評価",
        table(focus, 20),
    ]
    md_path.write_text("\n".join(md) + "\n", encoding="utf-8")
    write_rule()
    print(f"latest_date: {date_s}")
    print(f"markdown: {md_path}")
    print(f"csv: {csv_path}")
    print(f"buy={len(buy)} monster={len(monster)} watch={len(watch)}")


if __name__ == "__main__":
    main()
