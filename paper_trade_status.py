from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path

from paper_trade_log import DEFAULT_CSV_PATH, CSV_COLUMNS, read_rows


DEFAULT_OUTPUT_PATH = Path("output/paper_trade_status.md")
DEFAULT_PROXIMITY_PCT = Decimal("3")
TWO_PLACES = Decimal("0.01")


@dataclass(frozen=True)
class StatusRow:
    row: dict[str, str]
    alerts: tuple[str, ...]


def decimal_or_none(value: str | None) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(value)
    except InvalidOperation as exc:
        raise ValueError(f"数値として解釈できません: {value}") from exc


def format_decimal(value: Decimal | None) -> str:
    if value is None:
        return ""
    return str(value.quantize(TWO_PLACES, rounding=ROUND_HALF_UP))


def proximity_pct(current: Decimal, reference: Decimal) -> Decimal:
    if reference == 0:
        return Decimal("Infinity")
    return abs(current - reference) / reference * Decimal("100")


def is_price_near(current: Decimal | None, reference: Decimal | None, threshold_pct: Decimal) -> bool:
    if current is None or reference is None:
        return False
    return proximity_pct(current, reference) <= threshold_pct


def latest_rows_by_code(rows: list[dict[str, str]]) -> list[dict[str, str]]:
    latest: dict[str, dict[str, str]] = {}
    for row in rows:
        code = row.get("code", "")
        if not code:
            continue
        current = latest.get(code)
        if current is None or row.get("date", "") >= current.get("date", ""):
            latest[code] = row
    return sorted(latest.values(), key=lambda item: (item.get("date", ""), item.get("code", "")))


def build_alerts(row: dict[str, str], threshold_pct: Decimal = DEFAULT_PROXIMITY_PCT) -> tuple[str, ...]:
    alerts: list[str] = []
    current_price = decimal_or_none(row.get("current_price"))
    target_price = decimal_or_none(row.get("target_price"))
    stop_price_6pct = decimal_or_none(row.get("stop_price_6pct"))
    stop_price_8pct = decimal_or_none(row.get("stop_price_8pct"))
    e_days_elapsed = decimal_or_none(row.get("e_days_elapsed"))

    if is_price_near(current_price, target_price, threshold_pct):
        alerts.append("利確接近")
    if is_price_near(current_price, stop_price_6pct, threshold_pct) or is_price_near(
        current_price, stop_price_8pct, threshold_pct
    ):
        alerts.append("損切り接近")
    if e_days_elapsed is not None and e_days_elapsed >= Decimal("20"):
        alerts.append("期限確認")
    return tuple(alerts)


def monitoring_status_rows(
    rows: list[dict[str, str]], threshold_pct: Decimal = DEFAULT_PROXIMITY_PCT
) -> list[StatusRow]:
    latest_rows = latest_rows_by_code(rows)
    monitoring_rows = [row for row in latest_rows if row.get("status") == "monitoring"]
    return [StatusRow(row=row, alerts=build_alerts(row, threshold_pct)) for row in monitoring_rows]


def count_by(rows: list[dict[str, str]], column: str) -> Counter[str]:
    return Counter(row.get(column, "") or "(空欄)" for row in rows)


def markdown_escape(value: str) -> str:
    return value.replace("|", "\\|").replace("\n", " ")


def markdown_table(headers: list[str], rows: list[list[str]]) -> str:
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for row in rows:
        lines.append("| " + " | ".join(markdown_escape(value) for value in row) + " |")
    return "\n".join(lines)


def build_count_table(counter: Counter[str]) -> str:
    rows = [[key, str(count)] for key, count in sorted(counter.items(), key=lambda item: (-item[1], item[0]))]
    return markdown_table(["項目", "件数"], rows)


def build_report(rows: list[dict[str, str]], threshold_pct: Decimal = DEFAULT_PROXIMITY_PCT) -> str:
    latest_rows = latest_rows_by_code(rows)
    status_rows = monitoring_status_rows(rows, threshold_pct)

    lines = [
        "# 紙トレード状態レポート",
        "",
        f"- 対象CSV最新行: {len(latest_rows)}件",
        f"- monitoring銘柄: {len(status_rows)}件",
        f"- 接近判定しきい値: {format_decimal(threshold_pct)}%",
        "",
        "## monitoring銘柄",
        "",
    ]

    if status_rows:
        lines.append(
            markdown_table(
                [
                    "日付",
                    "コード",
                    "銘柄名",
                    "分類",
                    "判断",
                    "E経過",
                    "現在値",
                    "利確目標",
                    "6%損切り",
                    "8%損切り",
                    "確認",
                ],
                [
                    [
                        item.row.get("date", ""),
                        item.row.get("code", ""),
                        item.row.get("name", ""),
                        item.row.get("classification", ""),
                        item.row.get("decision", ""),
                        item.row.get("e_days_elapsed", ""),
                        item.row.get("current_price", ""),
                        item.row.get("target_price", ""),
                        item.row.get("stop_price_6pct", ""),
                        item.row.get("stop_price_8pct", ""),
                        "、".join(item.alerts) if item.alerts else "",
                    ]
                    for item in status_rows
                ],
            )
        )
    else:
        lines.append("monitoringの銘柄はありません。")

    lines.extend(
        [
            "",
            "## classification別件数",
            "",
            build_count_table(count_by(latest_rows, "classification")),
            "",
            "## decision別件数",
            "",
            build_count_table(count_by(latest_rows, "decision")),
            "",
        ]
    )
    return "\n".join(lines)


def write_report(csv_path: Path, output_path: Path, threshold_pct: Decimal = DEFAULT_PROXIMITY_PCT) -> str:
    rows = read_rows(csv_path)
    report = build_report(rows, threshold_pct)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(report, encoding="utf-8")
    return report


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="紙トレード記録CSVから監視状況レポートを作成します。")
    parser.add_argument("--csv-path", default=str(DEFAULT_CSV_PATH), help="読み込みCSVパス")
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT_PATH), help="Markdown出力パス")
    parser.add_argument("--proximity-pct", default=str(DEFAULT_PROXIMITY_PCT), help="利確/損切り接近の判定しきい値(%)")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    output_path = Path(args.output)
    threshold_pct = decimal_or_none(args.proximity_pct)
    if threshold_pct is None:
        raise ValueError("--proximity-pct は数値で指定してください。")
    write_report(Path(args.csv_path), output_path, threshold_pct)
    print(f"出力しました: {output_path}")


if __name__ == "__main__":
    main()
