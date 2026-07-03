#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import math
import sys
import tempfile
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Iterable
from urllib.request import urlopen

import pandas as pd


JPX_LISTED_ISSUES_URL = "https://www.jpx.co.jp/markets/statistics-equities/misc/tvdivq0000001vg2-att/data_j.xls"
DEFAULT_TOP500 = Path("data/jp_stocks_top500.csv")
DEFAULT_TV_TXT = Path("data/tradingview_watchlist_top500.txt")
DEFAULT_TV_CSV = Path("data/tradingview_watchlist_top500.csv")
DEFAULT_DAILY = Path("data/jp_stocks_daily_yfinance_top500.csv")
DEFAULT_ERRORS = Path("data/jp_stocks_daily_yfinance_top500_errors.csv")


@dataclass(frozen=True)
class UniverseRow:
    code: str
    symbol: str
    name: str
    market: str
    avg_volume: float
    avg_turnover: float
    rank: int
    selected_reason: str


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="JPX一覧とyfinanceから売買代金上位500銘柄リストと日足CSVを作成します。")
    parser.add_argument("--top-n", type=int, default=500)
    parser.add_argument("--liquidity-days", type=int, default=90, help="流動性計算に使う暦日数")
    parser.add_argument("--history-days", type=int, default=430, help="top500の日足取得に使う暦日数")
    parser.add_argument("--batch-size", type=int, default=80)
    parser.add_argument("--jpx-url", default=JPX_LISTED_ISSUES_URL)
    parser.add_argument("--top500-output", type=Path, default=DEFAULT_TOP500)
    parser.add_argument("--tv-txt-output", type=Path, default=DEFAULT_TV_TXT)
    parser.add_argument("--tv-csv-output", type=Path, default=DEFAULT_TV_CSV)
    parser.add_argument("--daily-output", type=Path, default=DEFAULT_DAILY)
    parser.add_argument("--errors-output", type=Path, default=DEFAULT_ERRORS)
    parser.add_argument("--skip-fetch", action="store_true", help="既存日足CSVからtop500リストだけ再作成する")
    return parser.parse_args()


def normalize_code(value: object) -> str:
    code = str(value).strip().upper()
    if code.endswith(".0"):
        code = code[:-2]
    return code


def ticker_for(code: str) -> str:
    return f"{code}.T"


def download_jpx_list(url: str) -> pd.DataFrame:
    with urlopen(url, timeout=30) as response:
        payload = response.read()
    with tempfile.NamedTemporaryFile(suffix=".xls") as handle:
        handle.write(payload)
        handle.flush()
        return pd.read_excel(handle.name)


def load_jpx_codes(url: str) -> pd.DataFrame:
    raw = download_jpx_list(url)
    code_col = next(col for col in raw.columns if "コード" in str(col))
    name_col = next(col for col in raw.columns if "銘柄名" in str(col))
    market_col = next((col for col in raw.columns if "市場" in str(col) or "市場・商品区分" in str(col)), None)
    df = raw[[code_col, name_col] + ([market_col] if market_col else [])].copy()
    df.columns = ["code", "name"] + (["market"] if market_col else [])
    if "market" not in df.columns:
        df["market"] = "TSE"
    df["code"] = df["code"].map(normalize_code)
    df["name"] = df["name"].astype(str).str.strip()
    df["market"] = df["market"].astype(str).str.strip()
    df = df[df["code"].str.fullmatch(r"(?:\d{4,5}|\d{3}[A-Z])", na=False)]
    df = df[df["market"].str.contains("プライム|スタンダード|グロース|REIT|ETF", regex=True, na=False)]
    return df.drop_duplicates("code").reset_index(drop=True)


def import_yfinance():
    try:
        import yfinance as yf
    except ModuleNotFoundError as exc:
        raise SystemExit("yfinanceが未導入です。`python3 -m pip install yfinance openpyxl xlrd`を実行してください。") from exc
    return yf


def flatten_history(downloaded: pd.DataFrame, tickers: list[str]) -> dict[str, pd.DataFrame]:
    if downloaded.empty:
        return {}
    result: dict[str, pd.DataFrame] = {}
    if isinstance(downloaded.columns, pd.MultiIndex):
        first_level = set(str(item) for item in downloaded.columns.get_level_values(0))
        ticker_level = 0 if any(ticker in first_level for ticker in tickers) else 1
        for ticker in tickers:
            try:
                frame = downloaded.xs(ticker, axis=1, level=ticker_level).copy()
            except KeyError:
                continue
            if not frame.empty:
                result[ticker] = frame
    else:
        if len(tickers) == 1:
            result[tickers[0]] = downloaded.copy()
    return result


def download_batch(yf, tickers: list[str], start: date, end: date) -> dict[str, pd.DataFrame]:
    data = yf.download(
        tickers,
        start=start.isoformat(),
        end=end.isoformat(),
        interval="1d",
        auto_adjust=False,
        progress=False,
        threads=True,
        group_by="ticker",
        repair=True,
    )
    return flatten_history(data, tickers)


def clean_price_frame(frame: pd.DataFrame) -> pd.DataFrame:
    rename = {col: str(col).title() for col in frame.columns}
    frame = frame.rename(columns=rename)
    needed = ["Open", "High", "Low", "Close", "Volume"]
    if any(col not in frame.columns for col in needed):
        return pd.DataFrame()
    frame = frame[needed].dropna().copy()
    frame = frame[(frame[needed] > 0).all(axis=1)]
    return frame


def row_name(code: str, jpx: pd.DataFrame) -> str:
    match = jpx.loc[jpx["code"] == code, "name"]
    return str(match.iloc[0]) if not match.empty else code


def market_name(code: str, jpx: pd.DataFrame) -> str:
    match = jpx.loc[jpx["code"] == code, "market"]
    return str(match.iloc[0]) if not match.empty else "TSE"


def select_top_turnover(jpx: pd.DataFrame, liquidity_frames: dict[str, pd.DataFrame], top_n: int) -> tuple[list[UniverseRow], list[dict[str, str]]]:
    rows: list[UniverseRow] = []
    errors: list[dict[str, str]] = []
    for _, issue in jpx.iterrows():
        code = str(issue["code"])
        ticker = ticker_for(code)
        frame = clean_price_frame(liquidity_frames.get(ticker, pd.DataFrame()))
        if frame.empty:
            errors.append({"code": code, "ticker": ticker, "error": "liquidity_history_empty"})
            continue
        avg_volume = float(frame["Volume"].tail(60).mean())
        avg_turnover = float((frame["Close"] * frame["Volume"]).tail(60).mean())
        if math.isnan(avg_turnover) or avg_turnover <= 0:
            errors.append({"code": code, "ticker": ticker, "error": "avg_turnover_invalid"})
            continue
        rows.append(
            UniverseRow(
                code=code,
                symbol=f"TSE:{code}",
                name=str(issue["name"]),
                market=str(issue["market"]),
                avg_volume=round(avg_volume, 2),
                avg_turnover=round(avg_turnover, 2),
                rank=0,
                selected_reason="取得済み日足の直近60本平均売買代金順",
            )
        )
    rows.sort(key=lambda item: item.avg_turnover, reverse=True)
    return [
        UniverseRow(item.code, item.symbol, item.name, item.market, item.avg_volume, item.avg_turnover, index, item.selected_reason)
        for index, item in enumerate(rows[:top_n], start=1)
    ], errors


def write_top500(path: Path, rows: Iterable[UniverseRow]) -> None:
    items = list(rows)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(UniverseRow.__dataclass_fields__.keys()))
        writer.writeheader()
        for row in items:
            writer.writerow(row.__dict__)


def write_tv_outputs(txt_path: Path, csv_path: Path, rows: Iterable[UniverseRow]) -> None:
    items = list(rows)
    txt_path.parent.mkdir(parents=True, exist_ok=True)
    txt_path.write_text("\n".join(item.symbol for item in items) + "\n", encoding="utf-8")
    with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["symbol", "code", "name", "rank"])
        for item in items:
            writer.writerow([item.symbol, item.code, item.name, item.rank])


def write_errors(path: Path, errors: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["code", "ticker", "error"])
        writer.writeheader()
        writer.writerows(errors)


def write_daily_csv(path: Path, rows: list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    rows.sort(key=lambda item: (str(item["code"]), str(item["date"])))
    seen = set()
    deduped = []
    for row in rows:
        key = (row["code"], row["date"])
        if key in seen:
            continue
        seen.add(key)
        deduped.append(row)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["date", "code", "name", "open", "high", "low", "close", "volume", "market"])
        writer.writeheader()
        writer.writerows(deduped)


def frames_for_codes(yf, codes: list[str], start: date, end: date, batch_size: int) -> tuple[dict[str, pd.DataFrame], list[dict[str, str]]]:
    frames: dict[str, pd.DataFrame] = {}
    errors: list[dict[str, str]] = []
    tickers = [ticker_for(code) for code in codes]
    for offset in range(0, len(tickers), batch_size):
        batch = tickers[offset : offset + batch_size]
        print(f"FETCH {offset + 1}-{offset + len(batch)}/{len(tickers)}", file=sys.stderr)
        try:
            frames.update(download_batch(yf, batch, start, end))
        except Exception as exc:
            for ticker in batch:
                errors.append({"code": ticker[:-2], "ticker": ticker, "error": str(exc)})
    return frames, errors


def build_daily_rows(top_rows: list[UniverseRow], history_frames: dict[str, pd.DataFrame], jpx: pd.DataFrame) -> tuple[list[dict[str, object]], list[dict[str, str]]]:
    rows: list[dict[str, object]] = []
    errors: list[dict[str, str]] = []
    for item in top_rows:
        ticker = ticker_for(item.code)
        frame = clean_price_frame(history_frames.get(ticker, pd.DataFrame()))
        if len(frame) < 120:
            errors.append({"code": item.code, "ticker": ticker, "error": f"history_bars_lt_120:{len(frame)}"})
            continue
        for index, bar in frame.iterrows():
            rows.append(
                {
                    "date": index.date().isoformat() if hasattr(index, "date") else str(index)[:10],
                    "code": item.code,
                    "name": row_name(item.code, jpx),
                    "open": round(float(bar["Open"]), 4),
                    "high": round(float(bar["High"]), 4),
                    "low": round(float(bar["Low"]), 4),
                    "close": round(float(bar["Close"]), 4),
                    "volume": int(float(bar["Volume"])),
                    "market": "TSE",
                }
            )
    return rows, errors


def main() -> None:
    args = parse_args()
    yf = import_yfinance()
    jpx = load_jpx_codes(args.jpx_url)
    print(f"JPX銘柄数: {len(jpx)}")

    today = date.today()
    liquidity_start = today - timedelta(days=args.liquidity_days)
    history_start = today - timedelta(days=args.history_days)
    end = today + timedelta(days=1)

    all_codes = jpx["code"].tolist()
    liquidity_frames, fetch_errors = frames_for_codes(yf, all_codes, liquidity_start, end, args.batch_size)
    top_rows, liquidity_errors = select_top_turnover(jpx, liquidity_frames, args.top_n)
    write_top500(args.top500_output, top_rows)
    write_tv_outputs(args.tv_txt_output, args.tv_csv_output, top_rows)

    top_codes = [item.code for item in top_rows]
    history_frames, history_fetch_errors = frames_for_codes(yf, top_codes, history_start, end, args.batch_size)
    daily_rows, history_errors = build_daily_rows(top_rows, history_frames, jpx)
    write_daily_csv(args.daily_output, daily_rows)
    write_errors(args.errors_output, fetch_errors + liquidity_errors + history_fetch_errors + history_errors)

    print(f"上位リスト件数: {len(top_rows)}")
    print(f"日足取得成功銘柄数: {len({row['code'] for row in daily_rows})}")
    print(f"日足取得失敗件数: {len(fetch_errors + liquidity_errors + history_fetch_errors + history_errors)}")
    print(f"日足行数: {len(daily_rows)}")
    print(f"出力: {args.top500_output}")
    print(f"出力: {args.daily_output}")
    print(f"出力: {args.errors_output}")


if __name__ == "__main__":
    main()
