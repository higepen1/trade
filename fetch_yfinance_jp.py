#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import re
import sys
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Iterable


DEFAULT_CODES = [
    "1605",
    "4063",
    "4502",
    "6501",
    "6758",
    "6861",
    "6902",
    "7011",
    "7012",
    "7013",
    "7201",
    "7203",
    "7267",
    "7751",
    "7974",
    "8001",
    "8002",
    "8031",
    "8035",
    "8053",
    "8058",
    "8306",
    "8316",
    "8411",
    "8591",
    "8604",
    "8766",
    "8801",
    "8802",
    "9020",
    "9022",
    "9101",
    "9104",
    "9432",
    "9433",
    "9434",
    "9983",
    "9984",
    "6098",
    "6857",
]


@dataclass(frozen=True)
class OutputRow:
    trading_date: str
    code: str
    name: str
    open: float
    high: float
    low: float
    close: float
    volume: int
    market: str = "TSE"


@dataclass(frozen=True)
class ErrorRow:
    code: str
    ticker: str
    error: str
    method: str
    start_date: str
    end_date: str
    attempts: int
    last_exception: str


class FetchError(ValueError):
    def __init__(self, errors: list[tuple[str, str]]) -> None:
        self.errors = errors
        self.method = errors[-1][0]
        self.last_exception = errors[-1][1]
        message = "; ".join(f"{method}失敗: {error}" for method, error in errors)
        super().__init__(message)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="yfinanceから日本株の日足CSVを暫定取得します")
    parser.add_argument("--codes", nargs="*", help="銘柄コード。例: 7203 8306 9984")
    parser.add_argument("--codes-file", type=Path, help="銘柄コード一覧。1行1コード、またはカンマ区切り")
    parser.add_argument("--days", type=int, default=270, help="取得対象の暦日数。初期値270日")
    parser.add_argument("--min-bars", type=int, default=120, help="必要な最低営業日数。初期値120")
    parser.add_argument("--sleep-seconds", type=float, default=1.0, help="銘柄ごとの取得後に待機する秒数。初期値1秒")
    parser.add_argument("--retry-count", type=int, default=3, help="取得失敗時の最大リトライ回数。初期値3回")
    parser.add_argument("--retry-sleep-seconds", type=float, default=3.0, help="リトライ前に待機する秒数。初期値3秒")
    parser.add_argument("--resume", action="store_true", help="既存出力CSVの成功済み銘柄を保持し、再取得をスキップする")
    parser.add_argument("--errors-only", action="store_true", help="既存エラーCSVに記録された失敗銘柄だけを再取得する")
    parser.add_argument("--batch-size", type=int, default=30, help="重複除去と中間保存を行う銘柄数。初期値30")
    parser.add_argument("--output", type=Path, default=Path("data/jp_stocks_daily_yfinance.csv"))
    parser.add_argument("--errors-output", type=Path, default=Path("data/jp_stocks_daily_yfinance_errors.csv"))
    return parser.parse_args()


def normalize_code(raw_code: str) -> str:
    code = raw_code.strip().upper()
    if code.endswith(".T"):
        code = code[:-2]
    if not re.fullmatch(r"(?:\d{4,5}|\d{3}[A-Z])", code):
        raise ValueError(f"日本株の銘柄コードとして扱えません: {raw_code}")
    return code


def to_yfinance_ticker(code: str) -> str:
    return f"{normalize_code(code)}.T"


def resolve_codes(cli_codes: list[str] | None, codes_file: Path | None) -> list[str]:
    raw_codes = list(cli_codes or [])
    if codes_file:
        raw_codes.extend(
            item
            for line in codes_file.read_text(encoding="utf-8-sig").splitlines()
            for item in line.split("#", 1)[0].split(",")
        )
    if not raw_codes:
        raw_codes = DEFAULT_CODES
    return list(dict.fromkeys(normalize_code(code) for code in raw_codes if code.strip()))


def fetch_history(yf: Any, ticker: str, start: date, end: date) -> tuple[Any, str]:
    errors = []
    methods = [
        (
            "download",
            lambda: yf.download(
                ticker,
                start=start.isoformat(),
                end=end.isoformat(),
                interval="1d",
                auto_adjust=False,
                progress=False,
                threads=False,
                group_by="column",
                repair=True,
            ),
        ),
        (
            "Ticker.history",
            lambda: yf.Ticker(ticker).history(
                start=start.isoformat(),
                end=end.isoformat(),
                interval="1d",
                auto_adjust=False,
                repair=True,
            ),
        ),
        (
            "Ticker.history(period=1y)",
            lambda: yf.Ticker(ticker).history(
                period="1y",
                interval="1d",
                auto_adjust=False,
                repair=True,
            ),
        ),
    ]
    for method, fetch in methods:
        try:
            history = fetch()
            if _history_is_empty(history):
                raise ValueError("日足データが空です")
            return history, method
        except Exception as exc:
            errors.append((method, str(exc)))
    raise FetchError(errors)


def fetch_history_with_retries(
    yf: Any,
    ticker: str,
    start: date,
    end: date,
    retry_count: int,
    retry_sleep_seconds: float = 3.0,
    sleep_fn: Any = time.sleep,
) -> tuple[Any, str, int]:
    attempts = retry_count + 1
    last_error = None
    for attempt in range(1, attempts + 1):
        try:
            history, method = fetch_history(yf, ticker, start, end)
            return history, method, attempt
        except Exception as exc:
            last_error = exc
            if attempt < attempts:
                print(f"RETRY {ticker}: {attempt}/{attempts} {exc}", file=sys.stderr)
                sleep_fn(retry_sleep_seconds)
    raise last_error


def _history_is_empty(history: Any) -> bool:
    return history is None or history.empty


def rows_from_history(
    code: str,
    history: Any,
    name: str,
    start: date | None = None,
    end: date | None = None,
) -> list[OutputRow]:
    if history is None or history.empty:
        raise ValueError("日足データが空です")
    rows = []
    for index, series in history.iterrows():
        trading_date = _to_iso_date(index)
        if start and trading_date < start.isoformat():
            continue
        if end and trading_date >= end.isoformat():
            continue
        open_price = _extract_value(series, "Open")
        high = _extract_value(series, "High")
        low = _extract_value(series, "Low")
        close = _extract_value(series, "Close")
        volume = _extract_value(series, "Volume")
        if any(value is None for value in (open_price, high, low, close, volume)):
            continue
        if min(open_price, high, low, close, volume) <= 0:
            continue
        rows.append(
            OutputRow(
                trading_date=trading_date,
                code=code,
                name=name,
                open=round(open_price, 4),
                high=round(high, 4),
                low=round(low, 4),
                close=round(close, 4),
                volume=int(volume),
            )
        )
    if not rows:
        raise ValueError("有効なOHLCV行がありません")
    return rows


def _extract_value(series: Any, column: str) -> float | None:
    value = series.get(column)
    if value is None:
        matches = [item for key, item in series.items() if _column_name(key) == column]
        value = matches[0] if matches else None
    if value is None:
        return None
    if hasattr(value, "iloc"):
        value = value.iloc[0]
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return None if number != number else number


def _column_name(column: Any) -> str:
    if isinstance(column, tuple):
        return str(column[0])
    return str(column)


def _to_iso_date(value: Any) -> str:
    if hasattr(value, "date"):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return datetime.fromisoformat(str(value)).date().isoformat()


def ticker_name(yf: Any, ticker: str, code: str) -> str:
    try:
        info = yf.Ticker(ticker).get_info()
    except Exception:
        return code
    return str(info.get("shortName") or info.get("longName") or code)


def write_rows(path: Path, rows: Iterable[OutputRow]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(["date", "code", "name", "open", "high", "low", "close", "volume", "market"])
        for row in rows:
            writer.writerow(
                [
                    row.trading_date,
                    row.code,
                    row.name,
                    row.open,
                    row.high,
                    row.low,
                    row.close,
                    row.volume,
                    row.market,
                ]
            )


def append_rows(path: Path, rows: Iterable[OutputRow]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    write_header = not path.exists() or path.stat().st_size == 0
    with path.open("a", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        if write_header:
            writer.writerow(["date", "code", "name", "open", "high", "low", "close", "volume", "market"])
        for row in rows:
            writer.writerow(
                [
                    row.trading_date,
                    row.code,
                    row.name,
                    row.open,
                    row.high,
                    row.low,
                    row.close,
                    row.volume,
                    row.market,
                ]
            )


def read_rows(path: Path) -> list[OutputRow]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8-sig") as handle:
        return [
            OutputRow(
                trading_date=row["date"],
                code=normalize_code(row["code"]),
                name=row["name"],
                open=float(row["open"]),
                high=float(row["high"]),
                low=float(row["low"]),
                close=float(row["close"]),
                volume=int(float(row["volume"])),
                market=row.get("market") or "TSE",
            )
            for row in csv.DictReader(handle)
        ]


def deduplicate_rows(rows: Iterable[OutputRow]) -> list[OutputRow]:
    deduplicated = {(row.code, row.trading_date): row for row in rows}
    return sorted(deduplicated.values(), key=lambda row: (row.code, row.trading_date))


def write_errors(path: Path, errors: Iterable[ErrorRow]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(["code", "ticker", "error", "method", "start_date", "end_date", "attempts", "last_exception"])
        for error in errors:
            writer.writerow(
                [
                    error.code,
                    error.ticker,
                    error.error,
                    error.method,
                    error.start_date,
                    error.end_date,
                    error.attempts,
                    error.last_exception,
                ]
            )


def read_error_codes(path: Path) -> list[str]:
    if not path.exists():
        raise SystemExit(f"--errors-onlyを指定しましたが、エラーCSVがありません: {path}")
    with path.open(newline="", encoding="utf-8-sig") as handle:
        return list(dict.fromkeys(normalize_code(row["code"]) for row in csv.DictReader(handle)))


def checkpoint(output: Path, errors_output: Path, errors: list[ErrorRow]) -> list[OutputRow]:
    rows = deduplicate_rows(read_rows(output))
    write_rows(output, rows)
    write_errors(errors_output, errors)
    return rows


def import_yfinance() -> Any:
    try:
        import yfinance as yf
    except ModuleNotFoundError as exc:
        raise SystemExit("yfinanceが未導入です。`python3 -m pip install yfinance`を実行してください。") from exc
    return yf


def main() -> None:
    args = parse_args()
    if args.days < 180:
        raise SystemExit("--daysは180以上を指定してください")
    if args.min_bars < 120:
        raise SystemExit("--min-barsは120以上を指定してください")
    if args.sleep_seconds < 0:
        raise SystemExit("--sleep-secondsは0以上を指定してください")
    if args.retry_sleep_seconds < 0:
        raise SystemExit("--retry-sleep-secondsは0以上を指定してください")
    if args.retry_count < 0:
        raise SystemExit("--retry-countは0以上を指定してください")
    if args.batch_size < 1:
        raise SystemExit("--batch-sizeは1以上を指定してください")

    codes = read_error_codes(args.errors_output) if args.errors_only else resolve_codes(args.codes, args.codes_file)
    yf = import_yfinance()
    end = date.today() + timedelta(days=1)
    start = end - timedelta(days=args.days)
    rows = read_rows(args.output) if args.resume or args.errors_only else []
    if not args.resume and not args.errors_only:
        write_rows(args.output, [])
    write_errors(args.errors_output, [])
    existing_codes = {row.code for row in rows}
    errors = []
    succeeded = 0
    skipped = 0

    for index, code in enumerate(codes, start=1):
        if code in existing_codes:
            skipped += 1
            print(f"SKIP {code}: 既存CSVに取得成功済み")
        else:
            ticker = to_yfinance_ticker(code)
            attempts = 0
            method = ""
            try:
                history, method, attempts = fetch_history_with_retries(
                    yf,
                    ticker,
                    start,
                    end,
                    args.retry_count,
                    retry_sleep_seconds=args.retry_sleep_seconds,
                )
                name = ticker_name(yf, ticker, code)
                ticker_rows = rows_from_history(code, history, name, start, end)
                if len(ticker_rows) < args.min_bars:
                    raise ValueError(f"営業日データ不足: {len(ticker_rows)}行。必要: {args.min_bars}行")
                append_rows(args.output, ticker_rows)
                succeeded += 1
                print(f"OK {code} {name}: {len(ticker_rows)}行 ({method}, {attempts}試行)")
            except Exception as exc:
                attempts = attempts or args.retry_count + 1
                error_method = getattr(exc, "method", None) or method or "validation"
                last_exception = getattr(exc, "last_exception", None) or str(exc)
                errors.append(
                    ErrorRow(
                        code,
                        ticker,
                        str(exc),
                        error_method,
                        start.isoformat(),
                        end.isoformat(),
                        attempts,
                        last_exception,
                    )
                )
                write_errors(args.errors_output, errors)
                print(f"ERROR {code}: {exc} ({attempts}試行)", file=sys.stderr)
            time.sleep(args.sleep_seconds)
        if index % args.batch_size == 0:
            rows = checkpoint(args.output, args.errors_output, errors)
            print(f"CHECKPOINT {index}/{len(codes)}銘柄: {len(rows)}行を保存")

    rows = checkpoint(args.output, args.errors_output, errors)
    output_codes = {row.code for row in rows}
    print(f"取得対象銘柄数: {len(codes)}")
    print(f"取得成功銘柄数: {succeeded}")
    print(f"取得失敗銘柄数: {len(errors)}")
    print(f"スキップ銘柄数: {skipped}")
    print(f"出力CSVの行数: {len(rows)}")
    print(f"出力CSVの銘柄数: {len(output_codes)}")
    print(f"エラーCSVの件数: {len(errors)}")
    print(f"出力CSV: {args.output.resolve()}")
    print(f"エラーCSV: {args.errors_output.resolve()}")
    if not rows:
        raise SystemExit("取得できた銘柄がありません")


if __name__ == "__main__":
    main()
