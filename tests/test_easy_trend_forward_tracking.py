from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

import run_easy_trend_daily_and_notify as notify
import track_easy_trend_forward as ft


def candidate(code: str = "1001", action: str = "aggressive_buy_candidate") -> dict[str, object]:
    return {
        "code": code,
        "name": f"銘柄{code}",
        "close": 1000.0,
        "aggressive_action": action,
        "aggressive_grade": "A",
        "expectancy_grade": "B",
        "pf_20d": 2.0,
        "plus10_rate": 60.0,
        "lot_plan": {
            "stop_line": "850",
            "take_profit_line": "1250",
        },
    }


def payload(day: str, rows: list[dict[str, object]]) -> dict[str, object]:
    return {"date": day, "buy_candidates": rows}


def test_entry_duplicate_prevention_open_position():
    log = ft.append_new_entries(pd.DataFrame(columns=ft.FORWARD_COLUMNS), payload("2026-07-01", [candidate()]))
    log = ft.append_new_entries(log, payload("2026-07-02", [candidate()]))
    assert len(log) == 1
    assert log.iloc[0]["entry_date"] == "2026-07-01"


def test_stop_close():
    log = ft.append_new_entries(pd.DataFrame(columns=ft.FORWARD_COLUMNS), payload("2026-07-01", [candidate()]))
    daily = pd.DataFrame(
        [{"date": "2026-07-02", "code": "1001", "open": 900, "high": 910, "low": 840, "close": 860}]
    )
    out = ft.update_open_positions(log, daily, "2026-07-02")
    assert out.iloc[0]["status"] == "closed"
    assert out.iloc[0]["exit_reason"] == "stop"
    assert float(out.iloc[0]["exit_price"]) == 850


def test_stop_gap_uses_open():
    log = ft.append_new_entries(pd.DataFrame(columns=ft.FORWARD_COLUMNS), payload("2026-07-01", [candidate()]))
    daily = pd.DataFrame(
        [{"date": "2026-07-02", "code": "1001", "open": 820, "high": 900, "low": 810, "close": 880}]
    )
    out = ft.update_open_positions(log, daily, "2026-07-02")
    assert out.iloc[0]["exit_reason"] == "stop"
    assert float(out.iloc[0]["exit_price"]) == 820


def test_target_close_and_gap():
    base = pd.DataFrame(columns=ft.FORWARD_COLUMNS)
    log = ft.append_new_entries(base, payload("2026-07-01", [candidate("1001"), candidate("2002")]))
    daily = pd.DataFrame(
        [
            {"date": "2026-07-02", "code": "1001", "open": 1000, "high": 1260, "low": 990, "close": 1240},
            {"date": "2026-07-02", "code": "2002", "open": 1300, "high": 1310, "low": 1290, "close": 1305},
        ]
    )
    out = ft.update_open_positions(log, daily, "2026-07-02").sort_values("code")
    assert out.iloc[0]["exit_reason"] == "target"
    assert float(out.iloc[0]["exit_price"]) == 1250
    assert out.iloc[1]["exit_reason"] == "target"
    assert float(out.iloc[1]["exit_price"]) == 1300


def test_time_close_after_max_hold():
    log = ft.append_new_entries(pd.DataFrame(columns=ft.FORWARD_COLUMNS), payload("2026-01-01", [candidate()]))
    dates = pd.bdate_range("2026-01-02", periods=60)
    daily = pd.DataFrame(
        [{"date": d.date().isoformat(), "code": "1001", "open": 1000, "high": 1010, "low": 990, "close": 1015} for d in dates]
    )
    out = ft.update_open_positions(log, daily, dates[-1].date().isoformat())
    assert out.iloc[0]["exit_reason"] == "time"
    assert float(out.iloc[0]["exit_price"]) == 1015


def test_data_anomaly_close_excluded_from_summary():
    log = ft.append_new_entries(pd.DataFrame(columns=ft.FORWARD_COLUMNS), payload("2026-07-01", [candidate()]))
    daily = pd.DataFrame(
        [{"date": "2026-07-02", "code": "1001", "open": 1000, "high": 1010, "low": 990, "close": 1000, "split_taint": True}]
    )
    out = ft.update_open_positions(log, daily, "2026-07-02")
    summary = ft.tracking_summary(out)
    assert out.iloc[0]["exit_reason"] == "data_anomaly"
    assert summary["closed"] == 0
    assert summary["excluded_data_anomaly"] == 1


def test_summary_pf_win_rate_recent20():
    rows = []
    for i, ret in enumerate([10, -5, 20, -5] + [1] * 20, start=1):
        rows.append(
            {
                **{c: "" for c in ft.FORWARD_COLUMNS},
                "entry_date": "2026-01-01",
                "code": str(1000 + i),
                "bucket": "buy",
                "status": "closed",
                "exit_date": f"2026-02-{i:02d}",
                "exit_reason": "target" if ret > 0 else "stop",
                "return_pct": ret,
            }
        )
    summary = ft.tracking_summary(pd.DataFrame(rows))
    assert summary["closed"] == 24
    assert summary["win_rate"] == (22 / 24) * 100
    assert summary["pf"] == 50 / 10
    assert summary["recent20_pf"] == float("inf")
    assert summary["max_losing_streak"] == 1


def test_run_writes_log_and_summary(tmp_path):
    report = tmp_path / "daily_slack_report_2026-07-01.json"
    report.write_text(json.dumps(payload("2026-07-02", []), ensure_ascii=False), encoding="utf-8")
    daily = tmp_path / "daily.csv"
    pd.DataFrame(
        [{"date": "2026-07-02", "code": "1001", "open": 1000, "high": 1260, "low": 990, "close": 1250}]
    ).to_csv(daily, index=False)
    log = tmp_path / "forward_log.csv"
    pd.DataFrame(
        [
            {
                **{c: "" for c in ft.FORWARD_COLUMNS},
                "entry_date": "2026-07-01",
                "code": "1001",
                "name": "銘柄1001",
                "bucket": "buy",
                "entry_price": 1000,
                "stop_price": 850,
                "target_price": 1250,
                "status": "open",
            }
        ]
    ).to_csv(log, index=False)
    old_summary_dir = ft.SUMMARY_DIR
    ft.SUMMARY_DIR = tmp_path
    try:
        summary = ft.run(report, daily, log)
    finally:
        ft.SUMMARY_DIR = old_summary_dir
    assert summary["closed"] == 1
    assert log.exists()
    assert (tmp_path / "forward_tracking_summary_2026-07-02.md").exists()


def test_tracking_failure_does_not_affect_freshness_or_normal_notification(tmp_path, monkeypatch):
    marker = tmp_path / "failed.txt"
    monkeypatch.setattr(notify, "TRACKING_FAILURE_MARKER", marker)
    marker.write_text("failed", encoding="utf-8")
    pay = {
        "date": "2026-07-02",
        "counts": {"monster": 0, "aggressive_watch": 0},
        "market": {},
        "market_regime": {},
        "themes": {},
        "buy_candidates": [],
        "hero_watch": [],
    }
    text = notify.build_slack_summary(pay, Path("output/x.md"))
    assert "⚠️ トラッキング失敗" in text
    assert "データ異常" not in text
