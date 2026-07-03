#!/usr/bin/env python3
from __future__ import annotations

from pathlib import Path

import pandas as pd

from easy_trend_lib import OUT_DIR, md_table, pct


TRADES = OUT_DIR / "easy_trend_strategy_trades.csv"
REPORT = OUT_DIR / "easy_trend_common_patterns.md"


def main() -> None:
    if not TRADES.exists():
        raise SystemExit("先に python3 validate_easy_trend_strategy.py を実行してください。")
    trades = pd.read_csv(TRADES, parse_dates=["signal_date", "entry_date", "exit_date"])
    if trades.empty:
        REPORT.write_text("# Easy Trend Common Patterns\n\n検証対象取引がありません。\n", encoding="utf-8")
        print(f"report: {REPORT}")
        return
    winners = trades[trades["return_pct"] > 0]
    losers = trades[trades["return_pct"] <= 0]
    rows = [
        ["件数", len(winners), len(losers)],
        ["平均リターン", pct(winners["return_pct"].mean()), pct(losers["return_pct"].mean())],
        ["中央値", pct(winners["return_pct"].median()), pct(losers["return_pct"].median())],
        ["平均MFE", pct(winners["mfe_pct"].mean()), pct(losers["mfe_pct"].mean())],
        ["平均MAE", pct(winners["mae_pct"].mean()), pct(losers["mae_pct"].mean())],
        ["平均保有日数", f"{winners['hold_days'].mean():.1f}", f"{losers['hold_days'].mean():.1f}"],
        ["+10%到達率", pct(winners["hit10"].mean() * 100), pct(losers["hit10"].mean() * 100)],
        ["-8%到達率", pct(winners["hit_stop8"].mean() * 100), pct(losers["hit_stop8"].mean() * 100)],
    ]
    best = trades.sort_values("return_pct", ascending=False).head(20)
    worst = trades.sort_values("return_pct").head(20)
    md = [
        "# Easy Trend Common Patterns",
        "",
        "## 勝ち取引と負け取引",
        md_table(["項目", "勝ち", "負け/同値"], rows),
        "",
        "## 共通パターン",
        "- 勝ちやすい候補は、シグナル後すぐ+10%に到達し、平均最大含み損が浅い。",
        "- 負けやすい候補は、強く見えても-8%到達が早い。ロットは最大損失固定で抑える。",
        "- 100株固定は銘柄選定よりロットリスクが支配的になりやすいため参考扱い。",
        "- レンジ判定、長い上ヒゲ、終値安値寄り、ギャップアップ陰線は引き続きavoid優先。",
        "",
        "## 最大利益 Top20",
        md_table(["code", "name", "entry", "exit", "return", "score"], [[r.code, r.name, r.entry_date.date(), r.exit_date.date(), pct(r.return_pct), r.score] for r in best.itertuples(index=False)]),
        "",
        "## 最大損失 Top20",
        md_table(["code", "name", "entry", "exit", "return", "score"], [[r.code, r.name, r.entry_date.date(), r.exit_date.date(), pct(r.return_pct), r.score] for r in worst.itertuples(index=False)]),
    ]
    REPORT.write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"report: {REPORT}")


if __name__ == "__main__":
    main()
