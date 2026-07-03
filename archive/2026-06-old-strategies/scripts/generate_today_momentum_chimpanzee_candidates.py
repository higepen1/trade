#!/usr/bin/env python3
from __future__ import annotations

import pandas as pd

from momentum_chimpanzee_lib import (
    OUT_DIR,
    add_momentum_features,
    business_reality_note,
    chimpanzee_score,
    danger_flags,
    load_source_daily,
    md_table,
    social_heat_map,
    social_score,
    theme_tags,
)


def fnum(v, d=2):
    if v == "" or pd.isna(v):
        return "-"
    return f"{float(v):,.{d}f}".rstrip("0").rstrip(".")


def fp(v):
    if v == "" or pd.isna(v):
        return "-"
    return f"{float(v):.2f}%"


def classify(row: pd.Series, score: int, flags: list[str]) -> tuple[str, str, str, str]:
    danger_reason = ";".join(flags)
    split = bool(row.get("split_flag", False))
    low_value = float(row["value_avg20"]) < 50_000_000
    hot = float(row["ret1_pct"]) >= 15 or float(row["ret5_pct"]) >= 40
    bad = bool(row["danger_long_upper"]) or bool(row["danger_low_close"]) or bool(row["danger_gap_bear"])
    if split or low_value:
        return "avoid", "", danger_reason or "split/売買代金不足", "監視のみ"
    if score >= 85 and len(flags) <= 1 and float(row["value_avg20"]) >= 100_000_000:
        return "buy_candidate", "score>=85、資金流入、テーマ/相対強度あり", danger_reason, "最大損失1万円方式"
    if hot or bad or len(flags) >= 2:
        return "wait_pullback", "強いが過熱/足型警戒。押し目待ち", danger_reason, "単元未満または見送り"
    if score >= 75:
        return "monitor", "score>=75、監視候補", danger_reason, "最大損失5,000円方式"
    if score >= 65:
        return "theme_monitor", "テーマ監視", danger_reason, "監視のみ"
    return "", "", danger_reason, "監視のみ"


def main() -> None:
    daily, source, _ = load_source_daily()
    add_momentum_features(daily)
    social = social_heat_map()
    latest = max(pd.Timestamp(g["date"].max()).normalize() for g in daily.values())
    rows = []
    for code, g in daily.items():
        t = g[g["date"].dt.normalize().eq(latest)]
        if t.empty:
            continue
        row = t.iloc[-1]
        tags = theme_tags(code, str(row["name"]))
        score, reasons = chimpanzee_score(row, tags, social_score(social, row["date"], code))
        flags = danger_flags(row)
        action, buy_reason, danger_reason, lot = classify(row, score, flags)
        if not action and score < 60:
            continue
        rows.append(
            {
                "code": code,
                "name": row["name"],
                "date": latest.date().isoformat(),
                "score": score,
                "action": action,
                "buy_reason": buy_reason,
                "danger_reason": danger_reason,
                "recommended_lot": lot,
                "max_loss_estimate": float(row["close"]) * 0.08 * max(1, int(10_000 // (float(row["close"]) * 0.08))),
                "exit_rule": "Exit CまたはExit D" if action in {"buy_candidate", "monitor"} else "押し目確認後",
                "theme_tags": ";".join(tags),
                "business_note": business_reality_note(code, str(row["name"]), tags),
                "close": float(row["close"]),
                "value_avg20": float(row["value_avg20"]) if pd.notna(row["value_avg20"]) else 0,
                "value_ratio": float(row["value_ratio"]) if pd.notna(row["value_ratio"]) else 0,
                "volume_ratio": float(row["volume_ratio"]) if pd.notna(row["volume_ratio"]) else 0,
                "rel20_pct": float(row["rel20_pct"]) if pd.notna(row["rel20_pct"]) else 0,
                "rel60_pct": float(row["rel60_pct"]) if pd.notna(row["rel60_pct"]) else 0,
                "ret1_pct": float(row["ret1_pct"]) if pd.notna(row["ret1_pct"]) else 0,
                "ret5_pct": float(row["ret5_pct"]) if pd.notna(row["ret5_pct"]) else 0,
                "break20": bool(row["break20"]),
                "break60": bool(row["break60"]),
                "split_flag": bool(row["split_flag"]),
                "score_reasons": ";".join(reasons),
            }
        )
    out = pd.DataFrame(rows).sort_values(["score", "value_ratio", "rel20_pct"], ascending=[False, False, False]) if rows else pd.DataFrame()
    date_s = latest.date().isoformat()
    csv_path = OUT_DIR / f"today_momentum_chimpanzee_candidates_{date_s}.csv"
    md_path = OUT_DIR / f"today_momentum_chimpanzee_candidates_{date_s}.md"
    watch_path = OUT_DIR / f"momentum_chimpanzee_watchlist_{date_s}.txt"
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out.to_csv(csv_path, index=False, encoding="utf-8-sig")
    watch = out[out["action"].isin(["buy_candidate", "monitor", "wait_pullback"])].head(80) if not out.empty else out
    watch_path.write_text("\n".join(f"TSE:{c}" for c in watch["code"]) + ("\n" if len(watch) else ""), encoding="utf-8")
    def table(df):
        rows2 = [[r.code, r.name, r.score, r.action, r.buy_reason, r.danger_reason or "-", r.recommended_lot, fnum(r.max_loss_estimate), r.exit_rule, r.theme_tags, fnum(r.value_ratio), fnum(r.volume_ratio), fp(r.rel20_pct), fp(r.ret5_pct)] for r in df.head(40).itertuples(index=False)]
        return md_table(["code", "name", "score", "action", "buy_reason", "danger_reason", "lot", "max_loss", "exit", "theme", "value倍率", "vol倍率", "rel20", "ret5"], rows2)
    buy = out[out["action"].eq("buy_candidate")] if not out.empty else out
    mon = out[out["action"].eq("monitor")] if not out.empty else out
    wait = out[out["action"].eq("wait_pullback")] if not out.empty else out
    avoid = out[out["action"].eq("avoid")] if not out.empty else out
    md_path.write_text(
        "\n".join(
            [
                f"# 今日のモメンタムチンパンジー候補 {date_s}",
                "",
                f"データソース: {source}",
                "",
                "## 今日の結論",
                f"- 実弾候補: {len(buy)}",
                f"- 監視候補: {len(mon)}",
                f"- 押し目待ち: {len(wait)}",
                f"- 危険な急騰/除外: {len(avoid)}",
                f"- 新規買い: {'あり' if len(buy) else 'なし'}",
                "",
                "## 実弾候補",
                "該当なし" if buy.empty else table(buy),
                "",
                "## 監視候補",
                table(mon),
                "",
                "## 押し目待ち",
                table(wait),
                "",
                "## 危険な急騰・追わない",
                table(avoid),
                "",
                "## モメンタムチンパンジーランキング",
                table(out),
                "",
                "## TradingView監視リスト",
                "```text",
                "\n".join(f"TSE:{c}" for c in watch["code"]),
                "```",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"date={date_s} rows={len(out)} buy={len(buy)}")


if __name__ == "__main__":
    main()
