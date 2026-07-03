#!/usr/bin/env python3
from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

from easy_trend_lib import DEFAULT_DAILY, OUT_DIR, REPORT_COLUMNS, latest_scored, md_table, num, pct


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="今日の簡単トレンド銘柄候補を出力します。")
    p.add_argument("--daily", type=Path, default=DEFAULT_DAILY)
    return p.parse_args()


def tv_code(code: object) -> str:
    return f"TSE:{str(code)}"


def table(df: pd.DataFrame, limit: int = 30) -> str:
    headers = [
        "code",
        "name",
        "score",
        "action",
        "theme",
        "close",
        "reason",
        "danger",
        "trend",
        "easy",
        "flow",
        "rel",
        "theme_score",
        "range",
        "value_ratio",
        "volume_ratio",
        "rel20",
        "rel60",
        "ret5",
        "ret20",
        "ret60",
        "lot5k",
        "lot10k",
        "exit",
    ]
    rows = []
    for r in df.head(limit).itertuples(index=False):
        rows.append(
            [
                r.code,
                r.name,
                r.easy_trend_score,
                r.action,
                r.theme,
                num(r.close),
                r.buy_reason,
                r.danger_reason,
                r.trend_strength,
                r.easy_score,
                r.money_flow_score,
                r.relative_strength_score,
                r.theme_score,
                bool(r.range_flag),
                num(r.value_ratio),
                num(r.volume_ratio),
                pct(r.rel20),
                pct(r.rel60),
                pct(r.ret5),
                pct(r.ret20),
                pct(r.ret60),
                r.recommended_lot_5k,
                r.recommended_lot_10k,
                r.exit_rule,
            ]
        )
    return md_table(headers, rows) if rows else "該当なし"


def theme_section(df: pd.DataFrame, theme: str) -> str:
    x = df[df["theme"].astype(str).str.contains(theme, regex=False, na=False)].head(10)
    return "\n".join([f"### {theme}", table(x, 10)])


def write_outputs(latest: pd.Timestamp, df: pd.DataFrame) -> tuple[Path, Path, Path]:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    date_s = latest.date().isoformat()
    md_path = OUT_DIR / f"today_easy_trend_candidates_{date_s}.md"
    csv_path = OUT_DIR / f"today_easy_trend_candidates_{date_s}.csv"
    watch_path = OUT_DIR / f"easy_trend_watchlist_{date_s}.txt"

    extracted = df[df["action"].isin(["buy_candidate", "strong_watch", "wait_pullback", "avoid"])].copy()
    extracted[REPORT_COLUMNS].to_csv(csv_path, index=False, encoding="utf-8-sig")

    buy = extracted[extracted["action"].eq("buy_candidate")]
    strong = extracted[extracted["action"].eq("strong_watch")]
    pullback = extracted[extracted["action"].eq("wait_pullback")]
    avoid = extracted[extracted["action"].eq("avoid")]
    ranking = df.sort_values(["easy_trend_score", "trend_strength", "money_flow_score"], ascending=False).head(50)
    watch = pd.concat([buy, strong, pullback], ignore_index=True).drop_duplicates("code")
    watch_codes = [tv_code(c) for c in watch["code"].head(80)]
    watch_path.write_text("\n".join(watch_codes) + ("\n" if watch_codes else ""), encoding="utf-8")

    conclusion = "新規買いなし" if buy.empty else "最大損失5,000円から実弾候補を検討"
    themes = ["半導体", "AI", "電線", "データセンター", "電力インフラ", "ロボット", "銅", "防衛", "宇宙"]
    md = [
        f"# 今日の簡単トレンド銘柄 {date_s}",
        "",
        "※ このロット表示は旧基準(約8%/MA25/20日安値ストップ)です。実運用ではAggressive通知・Aggressiveレポートのfixed_stop_lot基準(損切り率15%/Monster20%)を使用してください。",
        "",
        "## 1. 今日の結論",
        f"- 実弾候補: {'あり' if len(buy) else 'なし'}",
        f"- 買ってよい銘柄数: {len(buy)}",
        f"- 強監視候補数: {len(strong)}",
        f"- 押し目待ち数: {len(pullback)}",
        f"- avoid数: {len(avoid)}",
        f"- 今日の方針: {conclusion}。100株固定ではなく最大損失から株数を逆算する。",
        "",
        "## 2. 実弾候補",
        table(buy, 30),
        "",
        "## 3. 強監視候補",
        table(strong, 30),
        "",
        "## 4. 押し目待ち",
        table(pullback, 30),
        "",
        "## 5. レンジ・危険・触らない",
        table(avoid.sort_values("easy_trend_score", ascending=False), 40),
        "",
        "## 6. 簡単トレンドランキング Top50",
        table(ranking, 50),
        "",
        "## 7. テーマ別ランキング",
    ]
    for theme in themes:
        md.extend(["", theme_section(ranking, theme)])
    md.extend(
        [
            "",
            "## 8. TradingView監視リスト",
            "```text",
            "\n".join(watch_codes),
            "```",
            "",
            "## 9. 今日の売買判断",
            "- buy_candidate があるなら最大損失5,000円から開始し、本命でも1万円までを基本にする。",
            "- buy_candidate がないなら新規買いなし。",
            "- strong_watch は監視のみ。",
            "- wait_pullback は押し目待ち。",
            "- avoid は買わない。",
            f"- 本日の判断: {conclusion}",
        ]
    )
    md_path.write_text("\n".join(md) + "\n", encoding="utf-8")
    return md_path, csv_path, watch_path


def main() -> None:
    args = parse_args()
    latest, df = latest_scored(args.daily)
    md_path, csv_path, watch_path = write_outputs(latest, df)
    counts = df["action"].value_counts().to_dict()
    print(f"latest_date: {latest.date().isoformat()}")
    print(f"buy_candidate: {counts.get('buy_candidate', 0)}")
    print(f"strong_watch: {counts.get('strong_watch', 0)}")
    print(f"wait_pullback: {counts.get('wait_pullback', 0)}")
    print(f"avoid: {counts.get('avoid', 0)}")
    print(f"markdown: {md_path}")
    print(f"csv: {csv_path}")
    print(f"watchlist: {watch_path}")


if __name__ == "__main__":
    main()
