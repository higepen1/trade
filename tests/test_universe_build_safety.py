from __future__ import annotations

from datetime import date, timedelta

import pandas as pd

import build_top2000_universe as b


def test_should_full_rebuild_forced(tmp_path, monkeypatch):
    monkeypatch.setattr(b, "OUT_UNIVERSE", tmp_path / "u.csv")
    monkeypatch.setattr(b, "PROCESSED_DAILY", tmp_path / "p.csv")
    monkeypatch.setattr(b, "FULL_REBUILD_MARKER", tmp_path / "m.txt")
    assert b.should_full_rebuild(force=True) is True


def test_should_full_rebuild_when_no_existing_data(tmp_path, monkeypatch):
    monkeypatch.setattr(b, "OUT_UNIVERSE", tmp_path / "u.csv")
    monkeypatch.setattr(b, "PROCESSED_DAILY", tmp_path / "p.csv")
    monkeypatch.setattr(b, "FULL_REBUILD_MARKER", tmp_path / "m.txt")
    assert b.should_full_rebuild() is True


def test_incremental_first_when_data_exists_and_no_marker(tmp_path, monkeypatch):
    # 既存データがあれば日次は増分優先(フル再構築の毎日連射がレートリミットの主因)。
    (tmp_path / "u.csv").write_text("x", encoding="utf-8")
    (tmp_path / "p.csv").write_text("x", encoding="utf-8")
    monkeypatch.setattr(b, "OUT_UNIVERSE", tmp_path / "u.csv")
    monkeypatch.setattr(b, "PROCESSED_DAILY", tmp_path / "p.csv")
    monkeypatch.setattr(b, "FULL_REBUILD_MARKER", tmp_path / "m.txt")
    assert b.should_full_rebuild() is False


def test_full_rebuild_weekly_cycle(tmp_path, monkeypatch):
    (tmp_path / "u.csv").write_text("x", encoding="utf-8")
    (tmp_path / "p.csv").write_text("x", encoding="utf-8")
    marker = tmp_path / "m.txt"
    monkeypatch.setattr(b, "OUT_UNIVERSE", tmp_path / "u.csv")
    monkeypatch.setattr(b, "PROCESSED_DAILY", tmp_path / "p.csv")
    monkeypatch.setattr(b, "FULL_REBUILD_MARKER", marker)
    marker.write_text(date.today().isoformat() + "\n", encoding="utf-8")
    assert b.should_full_rebuild() is False
    marker.write_text((date.today() - timedelta(days=b.FULL_REBUILD_INTERVAL_DAYS)).isoformat() + "\n", encoding="utf-8")
    assert b.should_full_rebuild() is True
    marker.write_text("broken", encoding="utf-8")
    assert b.should_full_rebuild() is True


def _fake_frame() -> pd.DataFrame:
    dates = pd.bdate_range("2026-06-01", periods=10)
    return pd.DataFrame(
        {"Open": 1000.0, "High": 1010.0, "Low": 990.0, "Close": 1000.0, "Volume": 100000},
        index=dates,
    )


def test_download_histories_retries_when_batch_mostly_missing(monkeypatch):
    calls = {"n": 0}

    def fake_download_batch(yf, tickers, start, end):
        calls["n"] += 1
        if calls["n"] == 1:
            return {}  # 全滅(レートリミット相当)
        return {t: _fake_frame() for t in tickers}

    monkeypatch.setattr(b, "import_yfinance", lambda: None)
    monkeypatch.setattr(b, "download_batch", fake_download_batch)
    monkeypatch.setattr(b, "RETRY_WAIT_SEC", 0.0)
    monkeypatch.setattr(b, "BATCH_DELAY_SEC", 0.0)
    jpx = pd.DataFrame({"code": ["1111", "2222"], "name": ["a", "b"], "market": ["p", "p"]})
    frames, errors = b.download_histories(jpx, date(2026, 6, 1), date(2026, 7, 4), batch_size=80)
    assert set(frames) == {"1111", "2222"}
    assert errors == []
    assert calls["n"] == 2


def test_download_histories_no_retry_for_minor_gaps(monkeypatch):
    # 上場廃止等でバッチの一部だけ欠ける場合はリトライしない(正常時の遅延防止)。
    calls = {"n": 0}

    def fake_download_batch(yf, tickers, start, end):
        calls["n"] += 1
        return {t: _fake_frame() for t in tickers if t != "2222.T"}

    monkeypatch.setattr(b, "import_yfinance", lambda: None)
    monkeypatch.setattr(b, "download_batch", fake_download_batch)
    monkeypatch.setattr(b, "RETRY_WAIT_SEC", 0.0)
    monkeypatch.setattr(b, "BATCH_DELAY_SEC", 0.0)
    jpx = pd.DataFrame({"code": ["1111", "2222", "3333"], "name": ["a", "b", "c"], "market": ["p", "p", "p"]})
    frames, errors = b.download_histories(jpx, date(2026, 6, 1), date(2026, 7, 4), batch_size=80)
    assert set(frames) == {"1111", "3333"}
    assert [e["code"] for e in errors] == ["2222"]
    assert calls["n"] == 1


def test_latest_rows_count():
    df = pd.DataFrame(
        {
            "date": ["2026-07-01", "2026-07-02", "2026-07-02"],
            "code": ["1111", "1111", "2222"],
        }
    )
    assert b.latest_rows_count(df) == 2
    assert b.latest_rows_count(pd.DataFrame(columns=["date", "code"])) == 0


def test_should_keep_existing_small_universe(monkeypatch):
    monkeypatch.setattr(b, "existing_processed_code_count", lambda: 2000)
    assert b.should_keep_existing([None] * 332, latest_rows=332) is True


def test_should_keep_existing_partial_latest_day(monkeypatch):
    # ユニバース数は足りていても、最新日の行数が閾値未満なら部分取得として既存を守る。
    monkeypatch.setattr(b, "existing_processed_code_count", lambda: 2000)
    assert b.should_keep_existing([None] * 2000, latest_rows=700) is True


def test_should_not_keep_when_full_rebuild_healthy(monkeypatch):
    monkeypatch.setattr(b, "existing_processed_code_count", lambda: 2000)
    assert b.should_keep_existing([None] * 2000, latest_rows=1900) is False


def test_should_not_keep_when_no_existing_data(monkeypatch):
    # 初回構築時(既存なし)は小さくても書き込む(ブートストラップ)。
    monkeypatch.setattr(b, "existing_processed_code_count", lambda: 0)
    assert b.should_keep_existing([None] * 332, latest_rows=332) is False


def _price_frame(dates: pd.DatetimeIndex, price: float) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "Open": price,
            "High": price * 1.01,
            "Low": price * 0.99,
            "Close": price,
            "Volume": 100000,
        },
        index=dates,
    )


def test_incremental_raw_write_preserves_history(tmp_path, monkeypatch):
    monkeypatch.setattr(b, "RAW_DIR", tmp_path)
    old_dates = pd.bdate_range("2021-07-01", periods=100)
    new_dates = pd.bdate_range(old_dates[-1], periods=10)
    b.write_raw_frames({"1234": _price_frame(old_dates, 1000.0)})
    # 増分更新(10日分)はmergeされ、5年分の履歴が消えないこと。
    b.write_raw_frames({"1234": _price_frame(new_dates, 1100.0)}, merge_existing=True)
    merged = pd.read_csv(tmp_path / "1234.csv", index_col=0, parse_dates=[0])
    assert len(merged) == len(set(old_dates) | set(new_dates))
    assert merged.index.min() == old_dates[0]
    assert merged.index.max() == new_dates[-1]
    # 重複日は増分側(keep=last)が優先される。
    assert float(merged.loc[new_dates[0], "Close"]) == 1100.0


def test_full_rebuild_raw_write_overwrites(tmp_path, monkeypatch):
    monkeypatch.setattr(b, "RAW_DIR", tmp_path)
    old_dates = pd.bdate_range("2021-07-01", periods=100)
    b.write_raw_frames({"1234": _price_frame(old_dates, 1000.0)})
    full_dates = pd.bdate_range("2021-07-01", periods=120)
    b.write_raw_frames({"1234": _price_frame(full_dates, 1200.0)})
    frame = pd.read_csv(tmp_path / "1234.csv", index_col=0, parse_dates=[0])
    assert len(frame) == 120
    assert float(frame["Close"].iloc[0]) == 1200.0


def test_snapshot_universe_success(tmp_path, monkeypatch):
    universe = tmp_path / "top2000_universe.csv"
    snapshot_dir = tmp_path / "snapshots"
    universe.write_text("code,name\n1234,テスト\n", encoding="utf-8")
    monkeypatch.setattr(b, "OUT_UNIVERSE", universe)
    monkeypatch.setattr(b, "UNIVERSE_SNAPSHOT_DIR", snapshot_dir)
    path = b.snapshot_universe(date(2026, 7, 3))
    assert path == snapshot_dir / "top2000_universe_2026-07-03.csv.gz"
    out = pd.read_csv(path, dtype={"code": str})
    assert out.to_dict("records") == [{"code": "1234", "name": "テスト", "snapshot_date": "2026-07-03"}]


def test_snapshot_universe_missing_source_is_noop(tmp_path, monkeypatch):
    monkeypatch.setattr(b, "OUT_UNIVERSE", tmp_path / "missing.csv")
    monkeypatch.setattr(b, "UNIVERSE_SNAPSHOT_DIR", tmp_path / "snapshots")
    assert b.snapshot_universe(date(2026, 7, 3)) is None
    assert not (tmp_path / "snapshots").exists()
