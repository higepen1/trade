from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

import run_easy_trend_daily_and_notify as notify
from easy_trend_lib import market_regime


THEME_MD = "\n".join(
    [
        "| theme | 銘柄数 | 平均score | 平均trend | 平均easy | 平均flow | S/A数 | 上位code |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
        "| 半導体 | 10 | 55.0 | 20.0 | 15.0 | 10.0 | 2 | 8035, 285A |",
    ]
)


def eval_row(code: str, **overrides) -> dict[str, object]:
    row = {
        "code": code,
        "name": f"銘柄{code}",
        "close": 1000.0,
        "action": "buy_candidate",
        "v2_action": "buy_candidate",
        "final_grade": "S",
        "trend_grade": "S",
        "easy_grade": "S",
        "timing_grade": "S",
        "theme_grade": "S",
        "risk_grade": "Low",
        "easy_trend_score": 85,
        "theme": "半導体",
        "risk_reason": "-",
        "one_line_judgement": "-",
        "expectancy_grade": "A",
        "pf_20d": 2.6,
        "plus10_rate": 70.0,
        "minus8_rate": 30.0,
        "avg_return_20d": 8.0,
        "avg_return_40d": 12.0,
        "ma25_deviation_pct": 5.0,
        "instrument_type": "individual_stock",
    }
    row.update(overrides)
    return row


def agg_row(code: str, action: str, grade: str = "S") -> dict[str, object]:
    return {
        "code": code,
        "aggressive_grade": grade,
        "aggressive_action": action,
        "aggressive_reason": "-",
        "aggressive_lot_10k": "66株(単元未満株前提)",
        "aggressive_lot_20k": "133株(単元未満株前提)",
    }


@pytest.fixture()
def merged_and_payload(tmp_path, monkeypatch):
    daily_rows = []
    for d in ["2026-07-01", "2026-07-02"]:
        for code in ["1001", "2002", "3003", "4004", "8035"]:
            daily_rows.append(
                {
                    "date": d,
                    "code": code,
                    "name": f"銘柄{code}",
                    "open": 990,
                    "high": 1010,
                    "low": 980,
                    "close": 1000,
                    "volume": 100000,
                }
            )
    daily_csv = tmp_path / "daily.csv"
    pd.DataFrame(daily_rows).to_csv(daily_csv, index=False)
    monkeypatch.setattr(notify, "DAILY_CSV", daily_csv)

    evaluation = pd.DataFrame(
        [
            eval_row("1001"),  # monster_buy_candidate
            eval_row("2002", theme_grade="A", expectancy_grade="B", pf_20d=2.1),  # aggressive_buy_candidate
            eval_row("3003", timing_grade="C", risk_grade="Medium"),  # watch
            eval_row("4004", easy_grade="B", pf_20d=5.0),  # no_trade: PFが高くても買い候補にしない
            eval_row("8035", timing_grade="C", risk_grade="Medium"),  # 主役級銘柄(監視)
        ]
    )
    aggressive = pd.DataFrame(
        [
            agg_row("1001", "monster_buy_candidate"),
            agg_row("2002", "aggressive_buy_candidate", grade="A"),
            agg_row("3003", "aggressive_watch", grade="B"),
            agg_row("4004", "aggressive_no_trade", grade="C"),
            agg_row("8035", "aggressive_watch", grade="B"),
        ]
    )
    merged = notify.merge_frames(evaluation, aggressive, None)
    status = {
        "latest": pd.Timestamp("2026-07-02"),
        "expected_latest": pd.Timestamp("2026-07-02").date(),
        "is_stale": False,
        "rows_ok": True,
        "target_codes": 4,
        "latest_rows": 4,
        "missing_critical": [],
        "update_note": "最新データ更新済み",
    }
    paths = {"evaluation_csv": tmp_path / "eval.csv"}
    report, payload = notify.make_report(merged, pd.Timestamp("2026-07-02"), status, paths, THEME_MD)
    return merged, report, payload


def test_no_trade_high_pf_not_in_buy_candidates(merged_and_payload):
    merged, report, payload = merged_and_payload
    buy_codes = {str(r["code"]) for r in payload["buy_candidates"]}
    assert "4004" not in buy_codes
    assert buy_codes == {"1001", "2002"}


def test_counts_match_between_report_and_payload(merged_and_payload):
    merged, report, payload = merged_and_payload
    counts = payload["counts"]
    action_buy = merged[merged["aggressive_action"].isin(notify.BUY_ACTIONS)]
    assert counts["aggressive_buy"] == len(action_buy) == 2
    assert counts["monster"] == 1
    assert counts["aggressive_watch"] == 2
    assert counts["buy_after_safety"] == len(payload["buy_candidates"])
    assert counts["demoted_by_safety"] == 0


def test_slack_summary_matches_payload_counts(merged_and_payload, tmp_path):
    merged, report, payload = merged_and_payload
    text = notify.build_slack_summary(payload, Path("output/daily_slack_report_2026-07-02.md"))
    assert text.startswith("🟢 Easy Trend Daily | 2026-07-02 (木)")
    assert f"🦖 MONSTER候補 (1)" in text
    assert f"⚡ BUY候補 (1)" in text


def test_slack_summary_never_says_katta(merged_and_payload):
    merged, report, payload = merged_and_payload
    text = notify.build_slack_summary(payload, Path("output/x.md"))
    assert "今日の行動：買う" not in text
    assert "📊 今日の判断: 買い候補あり(TV確認後に判断)" in text


def test_slack_summary_contains_checklist_when_buy(merged_and_payload):
    merged, report, payload = merged_and_payload
    text = notify.build_slack_summary(payload, Path("output/x.md"))
    assert "✅ 最終確認チェックリスト" in text
    for item in [
        "1️⃣ TradingViewでAGG BUY表示",
        "2️⃣ DANGERなし",
        "3️⃣ 25日線乖離が過熱しすぎていない",
        "4️⃣ 寄り付き価格で株数を再計算",
        "5️⃣ 決算・材料・出来高を確認",
    ]:
        assert item in text


def test_slack_summary_contains_stop_target_icons_and_monster_note(merged_and_payload):
    merged, report, payload = merged_and_payload
    text = notify.build_slack_summary(payload, Path("output/x.md"))
    assert "🛑 損切" in text
    assert "🎯 利確" in text
    assert "⚠️ Monster出口(-20%/+30%)は検証9件のみ。当面は通常ロット推奨。" in text
    assert "⬇️ 安全フィルタ降格" not in text


def test_slack_and_report_show_same_risk_tier(merged_and_payload):
    merged, report, payload = merged_and_payload
    text = notify.build_slack_summary(payload, Path("output/x.md"))
    tier = payload["risk_tier"]["tier"]
    assert f"リスクTier: {tier}" in report
    assert f"🎚️ リスクTier: {tier}" in text


def test_slack_summary_warns_on_date_mismatch(merged_and_payload):
    merged, report, payload = merged_and_payload
    # payloadのデータ日(2026-07-02)は実行日(実時間)と異なるはずなので警告が入る。
    text = notify.build_slack_summary(payload, Path("output/x.md"))
    from datetime import datetime

    if datetime.now().date().isoformat() != payload["date"]:
        assert notify.DATA_DATE_WARNING in text


def test_report_wording_and_checklist(merged_and_payload):
    merged, report, payload = merged_and_payload
    assert "今日の行動：買う" not in report
    assert "買い候補あり（TradingView確認後に判断）" in report
    assert "✅ 最終確認チェックリスト" in report
    assert "参考情報" in report


def test_monster_lot_uses_20_percent(merged_and_payload):
    merged, report, payload = merged_and_payload
    monster_rec = next(r for r in payload["buy_candidates"] if str(r["code"]) == "1001")
    normal_rec = next(r for r in payload["buy_candidates"] if str(r["code"]) == "2002")
    assert monster_rec["lot_plan"]["stop_line"] == "800"  # close 1000 × (1-0.20)
    assert normal_rec["lot_plan"]["stop_line"] == "850"  # close 1000 × (1-0.15)
    assert "50株" in monster_rec["lot_plan"]["lot_10k"]
    assert "66株" in normal_rec["lot_plan"]["lot_10k"]


def test_no_buy_day_is_notore_not_error(tmp_path, monkeypatch):
    daily_rows = []
    for d in ["2026-07-01", "2026-07-02"]:
        daily_rows.append(
            {"date": d, "code": "8035", "name": "銘柄8035", "open": 990, "high": 1010, "low": 980, "close": 1000, "volume": 100000}
        )
    daily_csv = tmp_path / "daily.csv"
    pd.DataFrame(daily_rows).to_csv(daily_csv, index=False)
    monkeypatch.setattr(notify, "DAILY_CSV", daily_csv)
    evaluation = pd.DataFrame([eval_row("8035", timing_grade="C", risk_grade="Medium")])
    aggressive = pd.DataFrame([agg_row("8035", "aggressive_watch", grade="B")])
    merged = notify.merge_frames(evaluation, aggressive, None)
    status = {
        "latest": pd.Timestamp("2026-07-02"),
        "expected_latest": pd.Timestamp("2026-07-02").date(),
        "is_stale": False,
        "rows_ok": True,
        "target_codes": 1,
        "latest_rows": 1,
        "missing_critical": [],
        "update_note": "最新データ更新済み",
    }
    report, payload = notify.make_report(merged, pd.Timestamp("2026-07-02"), status, {}, THEME_MD)
    assert "今日の判断：ノートレ" in report
    assert payload["counts"]["buy_after_safety"] == 0
    text = notify.build_slack_summary(payload, Path("output/x.md"))
    assert text.startswith("⚪ Easy Trend Daily | 2026-07-02 (木)")
    assert "ERROR" not in text
    assert "データ異常" not in text
    assert "👀 条件接近(監視)" in text


def test_error_report_is_clearly_distinct():
    text = notify.error_report("データ鮮度チェック", RuntimeError("データ未更新: 期待2026-07-02に対して最新2026-07-01"))
    assert "ERROR" in text
    assert text.startswith("🚨【Easy Trend ERROR / データ異常】")
    assert "データ異常" in text
    assert "ノートレ通知ではありません" in text
    assert "新規買い判断は行わないでください" in text


def test_market_regime_boundaries():
    df = pd.DataFrame(
        {
            "date": pd.date_range("2026-01-01", periods=26),
            "topix_close": [100 + i for i in range(25)] + [200],
            "topix_ma25": [100 + i for i in range(25)] + [124],
            "nikkei_close": [200 + i for i in range(25)] + [190],
            "nikkei_ma25": [200 + i for i in range(25)] + [223],
        }
    )
    regime = market_regime(df)
    assert regime["topix"]["above_ma25"] is True
    assert regime["topix"]["ma25_slope_positive"] is True
    assert regime["nikkei"]["above_ma25"] is False
    assert regime["nikkei"]["ma25_slope_positive"] is False
