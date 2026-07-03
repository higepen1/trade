from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

import run_easy_trend_daily_and_notify as notify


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


@pytest.fixture()
def gate_env(tmp_path, monkeypatch):
    """main()のゲート分岐をE2Eで検証するための隔離環境。

    - .envは読まない(load_dotenvを無効化)
    - run_steps/post_slackはモック
    - ログ・出力・データCSVは全てtmp配下
    """
    sent: list[str] = []
    out_dir = tmp_path / "output"
    log_dir = tmp_path / "logs"
    monkeypatch.setattr(notify, "OUT_DIR", out_dir)
    monkeypatch.setattr(notify, "LOG_DIR", log_dir)
    monkeypatch.setattr(notify, "LOG_PATH", log_dir / "test.log")
    monkeypatch.setattr(notify, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setattr(notify, "run_steps", lambda skip_run: None)
    monkeypatch.setattr(notify, "post_slack", lambda text, no_slack=False: sent.append(text) or True)
    monkeypatch.setattr(sys, "argv", ["run_easy_trend_daily_and_notify.py", "--skip-run"])
    return tmp_path, sent, out_dir


def test_main_stale_data_sends_error_not_normal(gate_env, monkeypatch):
    tmp_path, sent, out_dir = gate_env
    csv = tmp_path / "daily.csv"
    # 最新データを大きく過去に固定 → どの実行時刻でも必ずstale。
    _write_daily_csv(csv, "2026-01-05", ["285A", "8035", "6146"], prev="2026-01-02")
    monkeypatch.setattr(notify, "DAILY_CSV", csv)
    monkeypatch.setattr(notify, "MIN_NOTIFY_LATEST_ROWS", 3)

    rc = notify.main()

    assert rc == 1
    # error_report経由の通知が送られること。
    assert len(sent) == 1
    assert "ERROR" in sent[0] and "データ異常" in sent[0]
    assert "データ未更新" in sent[0]
    assert "データ鮮度チェック" in sent[0]
    # 通常通知(結論ブロック)ではないこと。
    assert "■ 結論" not in sent[0]
    assert "今日の判断" not in sent[0]
    # 通常レポート(daily_slack_report)が作られないこと。
    assert not list(out_dir.glob("daily_slack_report_*"))


def test_main_partial_rows_sends_error_not_normal(gate_env, monkeypatch):
    tmp_path, sent, out_dir = gate_env
    csv = tmp_path / "daily.csv"
    # 鮮度は合格させ(期待日をCSV最新日に固定)、行数だけを実閾値1600未満にする。
    _write_daily_csv(csv, "2026-07-02", ["285A", "8035", "6146"])
    monkeypatch.setattr(notify, "DAILY_CSV", csv)
    monkeypatch.setattr(notify, "expected_latest_data_date", lambda run_dt=None: date(2026, 7, 2))
    assert notify.MIN_NOTIFY_LATEST_ROWS == 1600  # 実運用閾値のままE2E

    rc = notify.main()

    assert rc == 1
    assert len(sent) == 1
    assert "ERROR" in sent[0] and "データ異常" in sent[0]
    assert "銘柄数不足" in sent[0]
    assert "■ 結論" not in sent[0]
    assert not list(out_dir.glob("daily_slack_report_*"))


def test_main_gate_logs_status_fields(gate_env, monkeypatch, caplog):
    tmp_path, sent, out_dir = gate_env
    csv = tmp_path / "daily.csv"
    _write_daily_csv(csv, "2026-01-05", ["285A", "8035", "6146"], prev="2026-01-02")
    monkeypatch.setattr(notify, "DAILY_CSV", csv)
    monkeypatch.setattr(notify, "MIN_NOTIFY_LATEST_ROWS", 3)

    import logging

    with caplog.at_level(logging.INFO):
        notify.main()
    joined = " ".join(r.getMessage() for r in caplog.records)
    assert "latest_data_date=2026-01-05" in joined
    assert "expected_data_date=" in joined
    assert "is_stale=True" in joined
