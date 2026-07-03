from __future__ import annotations

import argparse
import csv
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path


CSV_COLUMNS = [
    "date",
    "code",
    "name",
    "classification",
    "status",
    "e_days_elapsed",
    "score",
    "weekly_ok",
    "middle_recovery_ok",
    "upside_pct",
    "entry_price",
    "current_price",
    "target_price",
    "indicator_stop_price",
    "risk_pct",
    "stop_price_6pct",
    "stop_price_8pct",
    "result",
    "pnl_pct",
    "decision",
    "memo",
]

DEFAULT_CSV_PATH = Path("data/paper_trade_log.csv")
TWO_PLACES = Decimal("0.01")


def decimal_or_none(value: str | None) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(value)
    except InvalidOperation as exc:
        raise ValueError(f"数値として解釈できません: {value}") from exc


def format_decimal(value: Decimal) -> str:
    return str(value.quantize(TWO_PLACES, rounding=ROUND_HALF_UP))


def ensure_csv(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        return
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS)
        writer.writeheader()


def read_rows(path: Path) -> list[dict[str, str]]:
    ensure_csv(path)
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return [{column: row.get(column, "") for column in CSV_COLUMNS} for row in csv.DictReader(handle)]


def write_rows(path: Path, rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)


def build_row(args: argparse.Namespace) -> dict[str, str]:
    row = {column: "" for column in CSV_COLUMNS}
    for column in CSV_COLUMNS:
        value = getattr(args, column, None)
        if value is not None:
            row[column] = str(value)

    entry_price = decimal_or_none(row["entry_price"])
    current_price = decimal_or_none(row["current_price"])
    if entry_price is not None:
        row["stop_price_6pct"] = format_decimal(entry_price * Decimal("0.94"))
        row["stop_price_8pct"] = format_decimal(entry_price * Decimal("0.92"))
    if entry_price is not None and current_price is not None:
        row["pnl_pct"] = format_decimal((current_price - entry_price) / entry_price * Decimal("100"))
    return row


def upsert_row(path: Path, row: dict[str, str], *, update: bool = False) -> str:
    rows = read_rows(path)
    existing_index = next(
        (index for index, item in enumerate(rows) if item["date"] == row["date"] and item["code"] == row["code"]),
        None,
    )
    if existing_index is not None and not update:
        return f"同じdate/codeの行が既にあります: date={row['date']} code={row['code']}。更新する場合は--updateを付けてください。"
    if existing_index is not None:
        rows[existing_index] = row
        write_rows(path, rows)
        return f"更新しました: date={row['date']} code={row['code']}"
    rows.append(row)
    write_rows(path, rows)
    return f"追加しました: date={row['date']} code={row['code']}"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="日本株スイング戦略の紙トレード結果をCSVに記録します。")
    parser.add_argument("--csv-path", default=str(DEFAULT_CSV_PATH), help="記録先CSVパス")
    parser.add_argument("--update", action="store_true", help="同じdate/codeの既存行を更新する")
    parser.add_argument("--date", required=True)
    parser.add_argument("--code", required=True)
    parser.add_argument("--name", default="")
    parser.add_argument("--classification", default="")
    parser.add_argument("--status", default="")
    parser.add_argument("--e-days-elapsed", dest="e_days_elapsed", default="")
    parser.add_argument("--score", default="")
    parser.add_argument("--weekly-ok", dest="weekly_ok", default="")
    parser.add_argument("--middle-recovery-ok", dest="middle_recovery_ok", default="")
    parser.add_argument("--upside-pct", dest="upside_pct", default="")
    parser.add_argument("--entry-price", dest="entry_price", default="")
    parser.add_argument("--current-price", dest="current_price", default="")
    parser.add_argument("--target-price", dest="target_price", default="")
    parser.add_argument("--indicator-stop-price", dest="indicator_stop_price", default="")
    parser.add_argument("--risk-pct", dest="risk_pct", default="")
    parser.add_argument("--result", default="")
    parser.add_argument("--decision", default="")
    parser.add_argument("--memo", default="")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    path = Path(args.csv_path)
    row = build_row(args)
    message = upsert_row(path, row, update=args.update)
    print(message)


if __name__ == "__main__":
    main()
