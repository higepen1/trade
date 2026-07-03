#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import math
import ssl
import tempfile
import time
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from urllib.request import urlopen
from zoneinfo import ZoneInfo

import pandas as pd


JPX_LISTED_ISSUES_URL = "https://www.jpx.co.jp/markets/statistics-equities/misc/tvdivq0000001vg2-att/data_j.xls"
OUT_UNIVERSE = Path("data/top2000_universe.csv")
UNIVERSE_SNAPSHOT_DIR = Path("data/universe_snapshots")
RAW_DIR = Path("data/raw/top2000_daily")
PROCESSED_DIR = Path("data/processed/top2000_daily")
PROCESSED_DAILY = PROCESSED_DIR / "top2000_daily.csv"
ERRORS_CSV = Path("data/processed/top2000_daily/top2000_errors.csv")
REPORT_MD = Path("output/top2000_universe_build_report.md")
MIN_ACCEPTABLE_UNIVERSE = 1600
MIN_ACCEPTABLE_LATEST_ROWS = 1600

# レートリミット対策。バッチの欠け率がRETRY_MISSING_RATIOを超えたら
# スロットリングとみなしRETRY_WAIT_SEC待って再取得する。
DOWNLOAD_MAX_RETRIES = 2
BATCH_DELAY_SEC = 1.0
RETRY_WAIT_SEC = 20.0
RETRY_MISSING_RATIO = 0.5

# 日次は既存Top2000の増分更新を優先し、全銘柄フル再構築(リクエスト量が桁違い)は
# この間隔でのみ試みる。毎日のフル再構築連射がレートリミットの主因だったため。
FULL_REBUILD_INTERVAL_DAYS = 7
FULL_REBUILD_MARKER = PROCESSED_DIR / "last_full_rebuild_attempt.txt"
JST = ZoneInfo("Asia/Tokyo")


@dataclass(frozen=True)
class UniverseRow:
    code: str
    symbol: str
    name: str
    market: str
    avg_volume_60: float
    avg_turnover_60: float
    rank: int
    listing_bucket: str
    selected_reason: str


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="JPX全銘柄から直近60営業日平均売買代金Top2000と5年日足を構築します。")
    p.add_argument("--top-n", type=int, default=2000)
    p.add_argument("--history-years", type=int, default=5)
    p.add_argument("--liquidity-days", type=int, default=120)
    p.add_argument("--batch-size", type=int, default=80)
    p.add_argument("--jpx-url", default=JPX_LISTED_ISSUES_URL)
    p.add_argument("--skip-fetch", action="store_true", help="既存 processed CSV からレポートだけ再生成します。")
    p.add_argument("--no-incremental-on-partial", action="store_true", help="全銘柄取得が部分失敗した場合の既存Top2000増分更新を行いません。")
    p.add_argument("--full-rebuild", action="store_true", help="週次周期を待たずに全銘柄フル再構築を強制します。")
    return p.parse_args()


def md_table(headers: list[str], rows: list[list[object]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "| " + " | ".join(["---"] * len(headers)) + " |"]
    for row in rows:
        lines.append("| " + " | ".join(str(x).replace("|", "\\|") for x in row) + " |")
    return "\n".join(lines)


def normalize_code(value: object) -> str:
    code = str(value).strip().upper()
    if code.endswith(".0"):
        code = code[:-2]
    return code


def ticker_for(code: str) -> str:
    return f"{code}.T"


def urlopen_context() -> ssl.SSLContext | None:
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return None


def download_jpx_list(url: str) -> pd.DataFrame:
    with urlopen(url, timeout=30, context=urlopen_context()) as response:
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
    import yfinance as yf

    return yf


def flatten_history(downloaded: pd.DataFrame, tickers: list[str]) -> dict[str, pd.DataFrame]:
    if downloaded.empty:
        return {}
    out: dict[str, pd.DataFrame] = {}
    if isinstance(downloaded.columns, pd.MultiIndex):
        first_level = set(str(x) for x in downloaded.columns.get_level_values(0))
        ticker_level = 0 if any(t in first_level for t in tickers) else 1
        for ticker in tickers:
            try:
                x = downloaded.xs(ticker, axis=1, level=ticker_level).copy()
            except KeyError:
                continue
            if not x.empty:
                out[ticker] = x
    elif len(tickers) == 1:
        out[tickers[0]] = downloaded.copy()
    return out


def download_batch(yf, tickers: list[str], start: date, end: date) -> dict[str, pd.DataFrame]:
    data = yf.download(
        tickers,
        start=start.isoformat(),
        end=end.isoformat(),
        interval="1d",
        auto_adjust=False,
        repair=True,
        progress=False,
        threads=True,
        group_by="ticker",
    )
    return flatten_history(data, tickers)


def clean_price_frame(frame: pd.DataFrame) -> pd.DataFrame:
    if frame.empty:
        return pd.DataFrame()
    frame = frame.rename(columns={col: str(col).title() for col in frame.columns})
    needed = ["Open", "High", "Low", "Close", "Volume"]
    if any(col not in frame.columns for col in needed):
        return pd.DataFrame()
    frame = frame[needed].dropna().copy()
    frame = frame[(frame[needed] > 0).all(axis=1)]
    return frame


def download_histories(jpx: pd.DataFrame, start: date, end: date, batch_size: int) -> tuple[dict[str, pd.DataFrame], list[dict[str, str]]]:
    """バッチ取得+レートリミット対策のリトライ。

    バッチ内の欠け率がRETRY_MISSING_RATIO以下なら正常範囲(上場廃止・データ無し銘柄)
    とみなしリトライしない。欠け率がそれを超える場合はスロットリングとみなし、
    RETRY_WAIT_SEC待って欠けた銘柄だけを最大DOWNLOAD_MAX_RETRIES回再取得する。
    """
    yf = import_yfinance()
    frames: dict[str, pd.DataFrame] = {}
    errors: list[dict[str, str]] = []
    codes = jpx["code"].astype(str).tolist()
    tickers = [ticker_for(code) for code in codes]
    for offset in range(0, len(tickers), batch_size):
        batch = tickers[offset : offset + batch_size]
        print(f"download {offset + 1}-{offset + len(batch)} / {len(tickers)}", flush=True)
        remaining = batch
        last_error = "history_empty"
        for attempt in range(DOWNLOAD_MAX_RETRIES + 1):
            if attempt:
                print(f"retry {attempt}/{DOWNLOAD_MAX_RETRIES}: {len(remaining)} tickers after {RETRY_WAIT_SEC}s wait", flush=True)
                time.sleep(RETRY_WAIT_SEC)
            try:
                got = download_batch(yf, remaining, start, end)
            except Exception as exc:
                got = {}
                last_error = f"download_error:{type(exc).__name__}:{exc}"
            still_missing: list[str] = []
            for ticker in remaining:
                frame = clean_price_frame(got.get(ticker, pd.DataFrame()))
                if frame.empty:
                    still_missing.append(ticker)
                else:
                    frames[ticker.replace(".T", "")] = frame
            remaining = still_missing
            if not remaining or len(remaining) <= len(batch) * RETRY_MISSING_RATIO:
                break
        for ticker in remaining:
            errors.append({"code": ticker.replace(".T", ""), "ticker": ticker, "error": last_error})
        if BATCH_DELAY_SEC:
            time.sleep(BATCH_DELAY_SEC)
    return frames, errors


def build_universe(jpx: pd.DataFrame, frames: dict[str, pd.DataFrame], top_n: int) -> list[UniverseRow]:
    rows: list[UniverseRow] = []
    for _, issue in jpx.iterrows():
        code = str(issue["code"])
        frame = frames.get(code, pd.DataFrame())
        if frame.empty:
            continue
        avg_volume = float(frame["Volume"].tail(60).mean())
        avg_turnover = float((frame["Close"] * frame["Volume"]).tail(60).mean())
        if math.isnan(avg_turnover) or avg_turnover <= 0:
            continue
        listing_bucket = "5年相当" if len(frame) >= 1000 else "途中上場/短期データ"
        rows.append(
            UniverseRow(
                code=code,
                symbol=f"TSE:{code}",
                name=str(issue["name"]),
                market=str(issue["market"]),
                avg_volume_60=round(avg_volume, 2),
                avg_turnover_60=round(avg_turnover, 2),
                rank=0,
                listing_bucket=listing_bucket,
                selected_reason="直近60営業日平均売買代金順",
            )
        )
    rows.sort(key=lambda x: x.avg_turnover_60, reverse=True)
    return [
        UniverseRow(r.code, r.symbol, r.name, r.market, r.avg_volume_60, r.avg_turnover_60, i, r.listing_bucket, r.selected_reason)
        for i, r in enumerate(rows[:top_n], start=1)
    ]


def existing_processed_code_count() -> int:
    if not PROCESSED_DAILY.exists():
        return 0
    try:
        existing = pd.read_csv(PROCESSED_DAILY, dtype={"code": str}, usecols=["code"])
    except Exception:
        return 0
    return int(existing["code"].nunique())


def record_full_rebuild_attempt(day: date | None = None) -> None:
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    FULL_REBUILD_MARKER.write_text((day or date.today()).isoformat() + "\n", encoding="utf-8")


def should_full_rebuild(force: bool = False) -> bool:
    """全銘柄フル再構築を行うべきか。

    日次は既存Top2000の増分更新を優先する。フル再構築(ユニバース入替)は
    前回試行からFULL_REBUILD_INTERVAL_DAYS経過した場合のみ。
    """
    if force:
        return True
    if not OUT_UNIVERSE.exists() or not PROCESSED_DAILY.exists():
        return True
    if not FULL_REBUILD_MARKER.exists():
        # 既存データがあれば増分優先。週次周期はマーカー初期化後に始まる。
        return False
    try:
        last = date.fromisoformat(FULL_REBUILD_MARKER.read_text(encoding="utf-8").strip())
    except ValueError:
        return True
    return (date.today() - last).days >= FULL_REBUILD_INTERVAL_DAYS


def latest_rows_count(processed: pd.DataFrame) -> int:
    if processed.empty:
        return 0
    latest_date = processed["date"].max()
    return int(processed[processed["date"].eq(latest_date)]["code"].nunique())


def should_keep_existing(universe: list[UniverseRow], latest_rows: int | None = None) -> bool:
    """全銘柄再構築の結果が部分取得と疑われる場合、既存データを守る。

    ユニバース数だけでなく、最新日の銘柄数too few(例: 17時実行で当日行が出揃っていない)も
    部分失敗として扱う。
    """
    existing_count = existing_processed_code_count()
    partial = len(universe) < MIN_ACCEPTABLE_UNIVERSE or (
        latest_rows is not None and latest_rows < MIN_ACCEPTABLE_LATEST_ROWS
    )
    return partial and existing_count >= MIN_ACCEPTABLE_UNIVERSE


def write_partial_fetch_report(universe: list[UniverseRow], errors: list[dict[str, str]], start: date) -> None:
    REPORT_MD.parent.mkdir(parents=True, exist_ok=True)
    message = (
        "# Top2000ユニバース構築レポート\n\n"
        "取得成功銘柄数が少なすぎるため、既存のTop2000日足データを保持しました。\n\n"
        + md_table(
            ["項目", "値"],
            [
                ["今回取得ユニバース数", len(universe)],
                ["最低許容ユニバース数", MIN_ACCEPTABLE_UNIVERSE],
                ["既存処理済み銘柄数", existing_processed_code_count()],
                ["今回エラー数", len(errors)],
                ["開始日", start.isoformat()],
                ["処理", "既存データを保持"],
            ],
        )
        + "\n"
    )
    REPORT_MD.write_text(message, encoding="utf-8")


def rows_from_frames(universe: list[UniverseRow], frames: dict[str, pd.DataFrame]) -> pd.DataFrame:
    rows = []
    universe_by_code = {r.code: r for r in universe}
    for code, meta in universe_by_code.items():
        frame = frames.get(code, pd.DataFrame())
        if frame.empty:
            continue
        x = frame.reset_index().rename(columns={"Date": "date", "index": "date"})
        for _, row in x.iterrows():
            rows.append(
                {
                    "date": pd.Timestamp(row["date"]).date().isoformat(),
                    "code": code,
                    "name": meta.name,
                    "open": float(row["Open"]),
                    "high": float(row["High"]),
                    "low": float(row["Low"]),
                    "close": float(row["Close"]),
                    "volume": float(row["Volume"]),
                    "market": meta.market,
                }
            )
    if not rows:
        return pd.DataFrame(columns=["date", "code", "name", "open", "high", "low", "close", "volume", "market"])
    return pd.DataFrame(rows).sort_values(["code", "date"])


def write_raw_frames(frames: dict[str, pd.DataFrame], merge_existing: bool = False) -> None:
    """raw日足CSVを書き出す。

    merge_existing=True(増分更新時)は既存rawとマージして履歴を保持する。
    以前は増分更新の約10日分でraw 5年分を上書きしてしまっていた。
    """
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    for code, frame in frames.items():
        if frame.empty:
            continue
        path = RAW_DIR / f"{code}.csv"
        out = frame
        if merge_existing and path.exists():
            try:
                existing = pd.read_csv(path, index_col=0, parse_dates=[0])
                combined = pd.concat([existing, frame])
                combined = combined[~combined.index.duplicated(keep="last")].sort_index()
                out = combined
            except Exception:
                out = frame
        out.to_csv(path, encoding="utf-8-sig")


def write_outputs(
    universe: list[UniverseRow],
    frames: dict[str, pd.DataFrame],
    errors: list[dict[str, str]],
    start: date,
    processed: pd.DataFrame | None = None,
) -> None:
    OUT_UNIVERSE.parent.mkdir(parents=True, exist_ok=True)
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    REPORT_MD.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame([r.__dict__ for r in universe]).to_csv(OUT_UNIVERSE, index=False, encoding="utf-8-sig")
    write_raw_frames(frames)
    if processed is None:
        processed = rows_from_frames(universe, frames)
    processed.to_csv(PROCESSED_DAILY, index=False, encoding="utf-8-sig")
    pd.DataFrame(errors).to_csv(ERRORS_CSV, index=False, encoding="utf-8-sig")
    write_report(universe, processed, errors, start)


def snapshot_universe(snapshot_day: date | None = None) -> Path | None:
    """成功終了時のTop2000ユニバースをポイントインタイム素材として保存する。"""
    if not OUT_UNIVERSE.exists():
        return None
    day = snapshot_day or pd.Timestamp.now(tz=JST).date()
    df = pd.read_csv(OUT_UNIVERSE, dtype={"code": str})
    df["snapshot_date"] = day.isoformat()
    UNIVERSE_SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
    path = UNIVERSE_SNAPSHOT_DIR / f"top2000_universe_{day.isoformat()}.csv.gz"
    df.to_csv(path, index=False, encoding="utf-8-sig", compression="gzip")
    return path


def write_report(universe: list[UniverseRow], processed: pd.DataFrame, errors: list[dict[str, str]], start: date) -> None:
    if processed.empty:
        rows = []
        latest = pd.DataFrame()
    else:
        latest_date = processed["date"].max()
        latest = processed[processed["date"].eq(latest_date)].copy()
        latest["value"] = latest["close"] * latest["volume"]
        rows = [
            ["Top2000銘柄数", len(universe)],
            ["日足取得成功数", processed["code"].nunique()],
            ["日足取得失敗数", len(errors)],
            ["5年分データがある銘柄数", sum(1 for r in universe if r.listing_bucket == "5年相当")],
            ["途中上場銘柄数", sum(1 for r in universe if r.listing_bucket != "5年相当")],
            ["価格異常・分割異常で除外した銘柄数", "分析工程でsplit_flagとして除外"],
            ["最新日売買代金5,000万円以上", int((latest["value"] >= 50_000_000).sum())],
            ["最新日売買代金1億円以上", int((latest["value"] >= 100_000_000).sum())],
            ["開始日", start.isoformat()],
            ["処理済み日足CSV", PROCESSED_DAILY],
        ]
    REPORT_MD.write_text("# Top2000ユニバース構築レポート\n\n" + md_table(["項目", "値"], rows) + "\n", encoding="utf-8")


def report_from_existing() -> None:
    if not OUT_UNIVERSE.exists() or not PROCESSED_DAILY.exists():
        REPORT_MD.parent.mkdir(parents=True, exist_ok=True)
        REPORT_MD.write_text(
            "# Top2000ユニバース構築レポート\n\nTop2000日足データは未構築です。`python3 build_top2000_universe.py` をネットワーク利用可能な環境で実行してください。\n",
            encoding="utf-8",
        )
        return
    universe = [UniverseRow(**row) for row in pd.read_csv(OUT_UNIVERSE, dtype={"code": str}).to_dict("records")]
    processed = pd.read_csv(PROCESSED_DAILY, dtype={"code": str})
    errors = pd.read_csv(ERRORS_CSV).to_dict("records") if ERRORS_CSV.exists() else []
    write_report(universe, processed, errors, date.today() - timedelta(days=365 * 5 + 10))


def load_existing_universe() -> list[UniverseRow]:
    return [UniverseRow(**row) for row in pd.read_csv(OUT_UNIVERSE, dtype={"code": str}).to_dict("records")]


def merge_incremental_rows(existing: pd.DataFrame, incremental: pd.DataFrame) -> pd.DataFrame:
    if incremental.empty:
        return existing.copy()
    combined = pd.concat([existing, incremental], ignore_index=True)
    combined["date"] = pd.to_datetime(combined["date"]).dt.date.astype(str)
    return combined.drop_duplicates(["code", "date"], keep="last").sort_values(["code", "date"]).reset_index(drop=True)


def write_incremental_report(
    processed: pd.DataFrame,
    errors: list[dict[str, str]],
    start: date,
    previous_latest: date,
    incremental_rows: int,
) -> None:
    latest_date = processed["date"].max() if not processed.empty else "-"
    latest_rows = int(processed[processed["date"].eq(latest_date)]["code"].nunique()) if latest_date != "-" else 0
    rows = [
        ["処理", "既存Top2000を増分更新(日次デフォルト経路またはフル再構築部分失敗時のフォールバック)"],
        ["前回最新日", previous_latest.isoformat()],
        ["更新後最新日", latest_date],
        ["最新日銘柄数", latest_rows],
        ["増分行数", incremental_rows],
        ["増分取得エラー数", len(errors)],
        ["開始日", start.isoformat()],
        ["処理済み日足CSV", PROCESSED_DAILY],
    ]
    REPORT_MD.write_text("# Top2000ユニバース構築レポート\n\n" + md_table(["項目", "値"], rows) + "\n", encoding="utf-8")


def try_incremental_existing_update(end: date, batch_size: int) -> bool:
    if not OUT_UNIVERSE.exists() or not PROCESSED_DAILY.exists():
        return False
    existing = pd.read_csv(PROCESSED_DAILY, dtype={"code": str}, low_memory=False)
    if existing.empty:
        return False
    existing_dates = pd.to_datetime(existing["date"], errors="coerce")
    previous_latest = existing_dates.max().date()
    start = previous_latest - timedelta(days=10)
    universe = load_existing_universe()
    jpx = pd.DataFrame(
        [{"code": r.code, "name": r.name, "market": r.market} for r in universe]
    )
    frames, errors = download_histories(jpx, start, end, min(batch_size, 80))
    incremental = rows_from_frames(universe, frames)
    processed = merge_incremental_rows(existing, incremental)
    latest_date = pd.to_datetime(processed["date"], errors="coerce").max().date()
    latest_rows = int(processed[processed["date"].eq(latest_date.isoformat())]["code"].nunique())
    if latest_date <= previous_latest or latest_rows < MIN_ACCEPTABLE_LATEST_ROWS:
        return False
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    REPORT_MD.parent.mkdir(parents=True, exist_ok=True)
    write_raw_frames(frames, merge_existing=True)
    processed.to_csv(PROCESSED_DAILY, index=False, encoding="utf-8-sig")
    pd.DataFrame(errors).to_csv(ERRORS_CSV, index=False, encoding="utf-8-sig")
    write_incremental_report(processed, errors, start, previous_latest, len(incremental))
    return True


def main() -> None:
    args = parse_args()
    if args.skip_fetch:
        report_from_existing()
        return
    end = date.today() + timedelta(days=1)
    start = end - timedelta(days=365 * args.history_years + 20)
    if not should_full_rebuild(args.full_rebuild):
        # 日次デフォルト経路: 既存Top2000の増分更新のみ(リクエスト量を最小化しレートリミットを避ける)。
        if try_incremental_existing_update(end, args.batch_size):
            if not FULL_REBUILD_MARKER.exists():
                record_full_rebuild_attempt()
            snapshot_universe()
            print(
                f"incremental_first=1 existing_processed_codes={existing_processed_code_count()} "
                "kept_existing=0 incremental_update=1 raw_preserved=1 raw_merged=1"
            )
            return
        print("incremental_first_failed=1 falling back to full rebuild", flush=True)
    jpx = load_jpx_codes(args.jpx_url)
    record_full_rebuild_attempt()
    frames, errors = download_histories(jpx, start, end, args.batch_size)
    universe = build_universe(jpx, frames, args.top_n)
    processed = rows_from_frames(universe, frames)
    latest_rows = latest_rows_count(processed)
    if should_keep_existing(universe, latest_rows):
        if not args.no_incremental_on_partial and try_incremental_existing_update(end, args.batch_size):
            snapshot_universe()
            print(
                f"partial_fetch_universe={len(universe)} full_rebuild_latest_rows={latest_rows} "
                f"existing_processed_codes={existing_processed_code_count()} "
                "kept_existing=0 incremental_update=1 raw_preserved=1 raw_merged=1"
            )
            return
        write_partial_fetch_report(universe, errors, start)
        print(
            f"partial_fetch_universe={len(universe)} full_rebuild_latest_rows={latest_rows} "
            f"existing_processed_codes={existing_processed_code_count()} "
            "kept_existing=1 incremental_update=0 raw_preserved=1 raw_merged=0"
        )
        return
    write_outputs(universe, frames, errors, start, processed)
    snapshot_universe()
    print(
        f"universe={len(universe)} full_rebuild_success_count={int(processed['code'].nunique()) if not processed.empty else 0} "
        f"latest_rows={latest_rows} kept_existing=0 incremental_update=0 raw_preserved=0 raw_merged=0"
    )


if __name__ == "__main__":
    main()
