from __future__ import annotations

import csv
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from paper_trade_log import CSV_COLUMNS
from paper_trade_status import build_alerts, build_report, latest_rows_by_code, monitoring_status_rows, write_report


def make_row(**overrides: str) -> dict[str, str]:
    row = {column: "" for column in CSV_COLUMNS}
    row.update(
        {
            "date": "2026-06-05",
            "code": "6762",
            "name": "TDK",
            "classification": "注意E",
            "status": "monitoring",
            "e_days_elapsed": "6",
            "current_price": "4111",
            "target_price": "4176",
            "stop_price_6pct": "3568.24",
            "stop_price_8pct": "3492.32",
            "decision": "紙のみ",
        }
    )
    row.update(overrides)
    return row


class PaperTradeStatusTest(unittest.TestCase):
    def test_latest_rows_by_code_keeps_newest_row(self) -> None:
        rows = [
            make_row(date="2026-06-04", code="6504", name="古い", current_price="14935"),
            make_row(date="2026-06-05", code="6504", name="新しい", current_price="15325"),
            make_row(date="2026-06-05", code="6762", name="TDK"),
        ]

        latest = latest_rows_by_code(rows)

        self.assertEqual([row["code"] for row in latest], ["6504", "6762"])
        self.assertEqual(latest[0]["name"], "新しい")

    def test_monitoring_status_rows_extracts_only_monitoring_latest_rows(self) -> None:
        rows = [
            make_row(code="7735", status="monitoring", date="2026-06-04"),
            make_row(code="7735", status="take_profit", date="2026-06-05"),
            make_row(code="6762", status="monitoring", date="2026-06-05"),
        ]

        status_rows = monitoring_status_rows(rows)

        self.assertEqual(len(status_rows), 1)
        self.assertEqual(status_rows[0].row["code"], "6762")

    def test_build_alerts_detects_target_stop_and_deadline(self) -> None:
        target_alerts = build_alerts(make_row(current_price="4111", target_price="4176"), Decimal("3"))
        stop_alerts = build_alerts(make_row(current_price="3580", target_price="4176", stop_price_6pct="3568.24"), Decimal("3"))
        deadline_alerts = build_alerts(make_row(e_days_elapsed="20"), Decimal("3"))

        self.assertIn("利確接近", target_alerts)
        self.assertIn("損切り接近", stop_alerts)
        self.assertIn("期限確認", deadline_alerts)

    def test_build_report_outputs_monitoring_table_and_counts(self) -> None:
        rows = [
            make_row(code="6762", classification="注意E", decision="紙のみ"),
            make_row(code="6504", classification="リスク大サンプル", decision="見送り", current_price="15325"),
            make_row(code="7735", classification="利確済み成功サンプル", status="take_profit", decision="見送り"),
        ]

        report = build_report(rows)

        self.assertIn("## monitoring銘柄", report)
        self.assertIn("6762", report)
        self.assertIn("利確接近", report)
        self.assertIn("## classification別件数", report)
        self.assertIn("| 注意E | 1 |", report)
        self.assertIn("## decision別件数", report)
        self.assertIn("| 見送り | 2 |", report)

    def test_write_report_reads_csv_and_writes_markdown(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            csv_path = Path(directory) / "paper_trade_log.csv"
            output_path = Path(directory) / "paper_trade_status.md"
            with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS)
                writer.writeheader()
                writer.writerow(make_row())

            report = write_report(csv_path, output_path)

            self.assertTrue(output_path.exists())
            self.assertEqual(output_path.read_text(encoding="utf-8"), report)
            self.assertIn("紙トレード状態レポート", report)


if __name__ == "__main__":
    unittest.main()
