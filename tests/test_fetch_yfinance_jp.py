from __future__ import annotations

import csv
import tempfile
import unittest
from datetime import date
from pathlib import Path

from fetch_yfinance_jp import (
    ErrorRow,
    OutputRow,
    append_rows,
    deduplicate_rows,
    fetch_history,
    fetch_history_with_retries,
    normalize_code,
    read_error_codes,
    read_rows,
    resolve_codes,
    to_yfinance_ticker,
    write_errors,
    write_rows,
)


class FakeHistory:
    def __init__(self, empty: bool) -> None:
        self.empty = empty


class FakeTicker:
    def __init__(self, history: FakeHistory) -> None:
        self._history = history
        self.history_kwargs = None

    def history(self, **kwargs):
        self.history_kwargs = kwargs
        return self._history


class FakeYfinance:
    def __init__(self, downloads: list[FakeHistory], fallback: FakeHistory | list[FakeHistory]) -> None:
        self.downloads = downloads
        self.fallback = fallback
        self.download_kwargs = []
        self.tickers = []

    def download(self, ticker, **kwargs):
        self.download_kwargs.append((ticker, kwargs))
        return self.downloads.pop(0)

    def Ticker(self, ticker):
        history = self.fallback.pop(0) if isinstance(self.fallback, list) else self.fallback
        item = FakeTicker(history)
        self.tickers.append((ticker, item))
        return item


class FetchYfinanceJpTest(unittest.TestCase):
    def test_normalizes_japanese_stock_code(self) -> None:
        self.assertEqual(normalize_code("7203"), "7203")
        self.assertEqual(normalize_code("7203.T"), "7203")
        self.assertEqual(normalize_code("285A"), "285A")
        self.assertEqual(to_yfinance_ticker("285A"), "285A.T")
        self.assertEqual(to_yfinance_ticker("8306"), "8306.T")
        with self.assertRaises(ValueError):
            normalize_code("INVALID")

    def test_resolve_codes_deduplicates_cli_and_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "codes.txt"
            path.write_text("# 大型株\n7203,8306 # 金融\n9984\n", encoding="utf-8")
            codes = resolve_codes(["7203.T"], path)
        self.assertEqual(codes, ["7203", "8306", "9984"])

    def test_writes_screener_compatible_csv_and_errors(self) -> None:
        row = OutputRow(
            trading_date=date(2026, 5, 29).isoformat(),
            code="7203",
            name="トヨタ自動車",
            open=2800,
            high=2850,
            low=2780,
            close=2830,
            volume=7_000_000,
        )
        with tempfile.TemporaryDirectory() as directory:
            csv_path = Path(directory) / "prices.csv"
            errors_path = Path(directory) / "errors.csv"
            write_rows(csv_path, [row])
            write_errors(
                errors_path,
                [
                    ErrorRow(
                        "9999",
                        "9999.T",
                        "取得失敗",
                        "Ticker.history(period=1y)",
                        "2026-01-01",
                        "2026-05-31",
                        4,
                        "日足データが空です",
                    )
                ],
            )
            with csv_path.open(encoding="utf-8-sig") as handle:
                price = next(csv.DictReader(handle))
            with errors_path.open(encoding="utf-8-sig") as handle:
                error = next(csv.DictReader(handle))
        self.assertEqual(price["market"], "TSE")
        self.assertEqual(price["code"], "7203")
        self.assertEqual(error["ticker"], "9999.T")
        self.assertEqual(error["attempts"], "4")
        self.assertEqual(error["method"], "Ticker.history(period=1y)")
        self.assertEqual(error["last_exception"], "日足データが空です")

    def test_download_falls_back_to_ticker_history(self) -> None:
        yf = FakeYfinance([FakeHistory(empty=True)], FakeHistory(empty=False))
        history, method = fetch_history(yf, "7203.T", date(2026, 1, 1), date(2026, 5, 31))
        self.assertFalse(history.empty)
        self.assertEqual(method, "Ticker.history")
        _, kwargs = yf.download_kwargs[0]
        self.assertFalse(kwargs["progress"])
        self.assertFalse(kwargs["auto_adjust"])
        self.assertFalse(kwargs["threads"])
        self.assertEqual(kwargs["group_by"], "column")
        self.assertFalse(yf.tickers[0][1].history_kwargs["auto_adjust"])

    def test_falls_back_to_period_history(self) -> None:
        yf = FakeYfinance(
            [FakeHistory(empty=True)],
            [FakeHistory(empty=True), FakeHistory(empty=False)],
        )
        history, method = fetch_history(yf, "7203.T", date(2026, 1, 1), date(2026, 5, 31))
        self.assertFalse(history.empty)
        self.assertEqual(method, "Ticker.history(period=1y)")
        self.assertEqual(yf.tickers[1][1].history_kwargs["period"], "1y")

    def test_retries_after_download_and_fallback_are_empty(self) -> None:
        yf = FakeYfinance([FakeHistory(empty=True), FakeHistory(empty=False)], FakeHistory(empty=True))
        sleeps = []
        history, method, attempts = fetch_history_with_retries(
            yf,
            "7203.T",
            date(2026, 1, 1),
            date(2026, 5, 31),
            retry_count=3,
            sleep_fn=sleeps.append,
        )
        self.assertFalse(history.empty)
        self.assertEqual(method, "download")
        self.assertEqual(attempts, 2)
        self.assertEqual(sleeps, [3.0])

    def test_reads_existing_rows_for_resume(self) -> None:
        row = OutputRow("2026-05-29", "7203", "トヨタ自動車", 2800, 2850, 2780, 2830, 7_000_000)
        with tempfile.TemporaryDirectory() as directory:
            csv_path = Path(directory) / "prices.csv"
            write_rows(csv_path, [row])
            rows = read_rows(csv_path)
        self.assertEqual(rows, [row])

    def test_appends_rows_and_deduplicates_by_code_and_date(self) -> None:
        original = OutputRow("2026-05-29", "7203", "old", 2800, 2850, 2780, 2830, 7_000_000)
        replacement = OutputRow("2026-05-29", "7203", "new", 2801, 2851, 2781, 2831, 7_000_001)
        with tempfile.TemporaryDirectory() as directory:
            csv_path = Path(directory) / "prices.csv"
            append_rows(csv_path, [original])
            append_rows(csv_path, [replacement])
            rows = deduplicate_rows(read_rows(csv_path))
        self.assertEqual(rows, [replacement])

    def test_reads_error_codes_from_old_error_csv(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            errors_path = Path(directory) / "errors.csv"
            errors_path.write_text(
                "code,ticker,error,start_date,end_date,attempts\n7203,7203.T,empty,2026-01-01,2026-05-31,4\n",
                encoding="utf-8",
            )
            codes = read_error_codes(errors_path)
        self.assertEqual(codes, ["7203"])


if __name__ == "__main__":
    unittest.main()
