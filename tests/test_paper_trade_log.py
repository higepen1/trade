from __future__ import annotations

import argparse
import csv
import tempfile
import unittest
from pathlib import Path

from paper_trade_log import CSV_COLUMNS, build_row, ensure_csv, read_rows, upsert_row


def make_args(**overrides: str) -> argparse.Namespace:
    values = {column: "" for column in CSV_COLUMNS}
    values.update(
        {
            "date": "2026-06-02",
            "code": "7735",
            "name": "SCREEN",
            "classification": "注意E",
            "status": "monitoring",
            "entry_price": "11300",
            "current_price": "13345",
            "result": "監視中",
            "decision": "紙のみ",
            "memo": "テスト",
        }
    )
    values.update(overrides)
    return argparse.Namespace(**values)


class PaperTradeLogTest(unittest.TestCase):
    def test_creates_new_csv_with_header(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "paper_trade_log.csv"
            ensure_csv(path)
            with path.open(encoding="utf-8-sig", newline="") as handle:
                self.assertEqual(next(csv.reader(handle)), CSV_COLUMNS)

    def test_adds_one_row(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "paper_trade_log.csv"
            message = upsert_row(path, build_row(make_args()), update=False)
            rows = read_rows(path)
        self.assertIn("追加しました", message)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["code"], "7735")

    def test_prevents_duplicate_add(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "paper_trade_log.csv"
            upsert_row(path, build_row(make_args()), update=False)
            message = upsert_row(path, build_row(make_args(name="変更")), update=False)
            rows = read_rows(path)
        self.assertIn("--update", message)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["name"], "SCREEN")

    def test_update_replaces_existing_row(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "paper_trade_log.csv"
            upsert_row(path, build_row(make_args()), update=False)
            message = upsert_row(path, build_row(make_args(name="更新後", current_price="12430")), update=True)
            rows = read_rows(path)
        self.assertIn("更新しました", message)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["name"], "更新後")
        self.assertEqual(rows[0]["pnl_pct"], "10.00")

    def test_auto_calculates_stop_prices_and_pnl(self) -> None:
        row = build_row(make_args(entry_price="1000", current_price="1088.888"))
        self.assertEqual(row["stop_price_6pct"], "940.00")
        self.assertEqual(row["stop_price_8pct"], "920.00")
        self.assertEqual(row["pnl_pct"], "8.89")

    def test_saves_blank_values(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "paper_trade_log.csv"
            upsert_row(path, build_row(make_args(code="6954", entry_price="", current_price="7975")), update=False)
            rows = read_rows(path)
        self.assertEqual(rows[0]["entry_price"], "")
        self.assertEqual(rows[0]["stop_price_6pct"], "")
        self.assertEqual(rows[0]["pnl_pct"], "")


if __name__ == "__main__":
    unittest.main()
