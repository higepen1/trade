from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import pandas as pd
import pytest

import run_easy_trend_daily_and_notify as notify

try:
    import jpholiday  # noqa: F401

    HAS_JPHOLIDAY = True
except ImportError:
    HAS_JPHOLIDAY = False


def test_weekday_after_ready_hour_expects_same_day():
    # 2026-07-02は木曜。17:00以降の実行は当日データを期待する。
    assert notify.expected_latest_data_date(datetime(2026, 7, 2, 17, 0)) == date(2026, 7, 2)
    assert notify.expected_latest_data_date(datetime(2026, 7, 2, 23, 59)) == date(2026, 7, 2)


def test_weekday_before_ready_hour_expects_previous_market_day():
    assert notify.expected_latest_data_date(datetime(2026, 7, 2, 16, 59)) == date(2026, 7, 1)
    assert notify.expected_latest_data_date(datetime(2026, 7, 2, 9, 0)) == date(2026, 7, 1)


def test_monday_before_ready_hour_expects_previous_friday():
    # 2026-07-06は月曜。データ確定前は前週金曜(7/3)を期待する。
    assert notify.expected_latest_data_date(datetime(2026, 7, 6, 10, 0)) == date(2026, 7, 3)


def test_monday_after_ready_hour_expects_same_day():
    assert notify.expected_latest_data_date(datetime(2026, 7, 6, 17, 30)) == date(2026, 7, 6)


def test_weekend_expects_latest_market_day():
    # 2026-07-04(土)・07-05(日)は直近営業日の金曜7/3を期待する。
    assert notify.expected_latest_data_date(datetime(2026, 7, 4, 17, 0)) == date(2026, 7, 3)
    assert notify.expected_latest_data_date(datetime(2026, 7, 5, 9, 0)) == date(2026, 7, 3)


def test_year_end_and_new_year():
    # 12/31と1/1-1/3は休場。2026-12-30(水)が直近営業日になる。
    assert notify.expected_latest_data_date(datetime(2026, 12, 31, 17, 0)) == date(2026, 12, 30)
    assert notify.expected_latest_data_date(datetime(2027, 1, 1, 17, 0)) == date(2026, 12, 30)
    assert notify.expected_latest_data_date(datetime(2027, 1, 3, 17, 0)) == date(2026, 12, 30)


def test_ready_hour_env_override(monkeypatch):
    monkeypatch.setenv(notify.DATA_READY_HOUR_ENV, "19")
    assert notify.expected_latest_data_date(datetime(2026, 7, 2, 18, 0)) == date(2026, 7, 1)
    assert notify.expected_latest_data_date(datetime(2026, 7, 2, 19, 0)) == date(2026, 7, 2)


def test_ready_hour_env_invalid_falls_back_to_default(monkeypatch):
    monkeypatch.setenv(notify.DATA_READY_HOUR_ENV, "abc")
    assert notify.data_ready_hour() == notify.DEFAULT_DATA_READY_HOUR


@pytest.mark.skipif(HAS_JPHOLIDAY, reason="jpholiday導入時は祝日として判定される")
def test_without_jpholiday_national_holiday_is_not_detected_but_warned():
    # 2026-02-23(月・天皇誕生日)はjpholiday未導入だと営業日扱いになる。
    notify._JPHOLIDAY_WARNED = False
    assert notify.is_jp_market_closed(date(2026, 2, 23)) is False
    assert notify._JPHOLIDAY_WARNED is True


@pytest.mark.skipif(not HAS_JPHOLIDAY, reason="jpholiday未導入")
def test_with_jpholiday_national_holiday_is_closed():
    assert notify.is_jp_market_closed(date(2026, 2, 23)) is True


def test_jpholiday_missing_warning_reaches_error_notification(monkeypatch):
    monkeypatch.setattr(notify, "jpholiday_available", lambda: False)
    text = notify.error_report("データ鮮度チェック", RuntimeError("x"))
    assert "jpholiday未導入" in text
    assert "祝日判定が不完全" in text


def test_jpholiday_present_no_warning_in_error_notification(monkeypatch):
    monkeypatch.setattr(notify, "jpholiday_available", lambda: True)
    text = notify.error_report("データ鮮度チェック", RuntimeError("x"))
    assert "jpholiday未導入" not in text


def _write_daily_csv(path: Path, latest: str, codes: list[str], prev: str = "2026-06-30") -> None:
    rows = []
    for d in [prev, latest]:
        for code in codes:
            rows.append(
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
    pd.DataFrame(rows).to_csv(path, index=False)


def test_latest_data_status_fresh_data_passes(tmp_path, monkeypatch):
    csv = tmp_path / "daily.csv"
    _write_daily_csv(csv, "2026-07-02", ["285A", "8035", "6146"])
    monkeypatch.setattr(notify, "DAILY_CSV", csv)
    monkeypatch.setattr(notify, "MIN_NOTIFY_LATEST_ROWS", 3)
    status = notify.latest_data_status(run_dt=datetime(2026, 7, 2, 17, 5))
    assert status["is_stale"] is False
    assert status["rows_ok"] is True
    assert status["missing_critical"] == []
    assert status["latest_rows"] == 3


def test_latest_data_status_one_day_old_is_stale(tmp_path, monkeypatch):
    # 平日17:00実行で前日データ(1日古い)は通常通知させない。
    csv = tmp_path / "daily.csv"
    _write_daily_csv(csv, "2026-07-01", ["285A", "8035", "6146"], prev="2026-06-30")
    monkeypatch.setattr(notify, "DAILY_CSV", csv)
    monkeypatch.setattr(notify, "MIN_NOTIFY_LATEST_ROWS", 3)
    status = notify.latest_data_status(run_dt=datetime(2026, 7, 2, 17, 5))
    assert status["is_stale"] is True
    assert "データ未更新" in str(status["update_note"])


def test_latest_data_status_before_ready_hour_accepts_previous_day(tmp_path, monkeypatch):
    csv = tmp_path / "daily.csv"
    _write_daily_csv(csv, "2026-07-01", ["285A", "8035", "6146"], prev="2026-06-30")
    monkeypatch.setattr(notify, "DAILY_CSV", csv)
    monkeypatch.setattr(notify, "MIN_NOTIFY_LATEST_ROWS", 3)
    status = notify.latest_data_status(run_dt=datetime(2026, 7, 2, 12, 0))
    assert status["is_stale"] is False


def test_latest_data_status_partial_rows_blocked(tmp_path, monkeypatch):
    csv = tmp_path / "daily.csv"
    _write_daily_csv(csv, "2026-07-02", ["285A", "8035", "6146"])
    monkeypatch.setattr(notify, "DAILY_CSV", csv)
    monkeypatch.setattr(notify, "MIN_NOTIFY_LATEST_ROWS", 1600)
    status = notify.latest_data_status(run_dt=datetime(2026, 7, 2, 17, 5))
    assert status["rows_ok"] is False
    assert "銘柄数不足" in str(status["update_note"])


def test_latest_data_status_missing_critical_codes(tmp_path, monkeypatch):
    csv = tmp_path / "daily.csv"
    _write_daily_csv(csv, "2026-07-02", ["6146", "7203", "9984"])
    monkeypatch.setattr(notify, "DAILY_CSV", csv)
    monkeypatch.setattr(notify, "MIN_NOTIFY_LATEST_ROWS", 3)
    status = notify.latest_data_status(run_dt=datetime(2026, 7, 2, 17, 5))
    assert set(status["missing_critical"]) == {"285A", "8035"}
