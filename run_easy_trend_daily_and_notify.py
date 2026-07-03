#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import logging
import os
import ssl
import subprocess
import sys
import traceback
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib import request
from zoneinfo import ZoneInfo

import pandas as pd

from easy_trend_lib import (
    DEFAULT_INDICES,
    MONSTER_STOP_PCT,
    MONSTER_TAKE_PCT,
    RISK_TIER_LOSSES,
    TREND_STOP_PCT,
    TREND_TAKE_PCT,
    current_risk_tier,
    fixed_stop_lot,
    market_regime,
)


PROJECT_DIR = Path(__file__).resolve().parent
OUT_DIR = PROJECT_DIR / "output"
LOG_DIR = PROJECT_DIR / "logs"
LOG_PATH = LOG_DIR / "easy_trend_daily.log"
DAILY_CSV = PROJECT_DIR / "data/processed/top2000_daily/top2000_daily.csv"
TRACKING_FAILURE_MARKER = LOG_DIR / "easy_trend_forward_tracking_failed.txt"
FORWARD_LOG = PROJECT_DIR / "data/forward_tracking/forward_log.csv"
RISK_TIER_STATE = PROJECT_DIR / "data/forward_tracking/risk_tier_state.json"

# 買い候補として扱うのはこのactionのみ。通知側で独自に買い昇格させない。
BUY_ACTIONS = {"monster_buy_candidate", "aggressive_buy_candidate"}
# データ確定判定時刻(JST)。この時刻以降の営業日実行は「当日データ」を期待する。
DATA_READY_HOUR_ENV = "EASY_TREND_DATA_READY_HOUR_JST"
DEFAULT_DATA_READY_HOUR = 17
# 通知前ゲート: 最新日の銘柄数がこの値未満なら部分取得とみなしデータ異常通知にする。
MIN_NOTIFY_LATEST_ROWS = 1600
# 最新日に存在すべき重要銘柄。欠けていたら警告する。
CRITICAL_CODES = ["285A", "8035"]

FINAL_CHECKLIST = """✅ 最終確認チェックリスト
  1️⃣ TradingViewでAGG BUY表示
  2️⃣ DANGERなし
  3️⃣ 25日線乖離が過熱しすぎていない
  4️⃣ 寄り付き価格で株数を再計算
  5️⃣ 決算・材料・出来高を確認"""

DATA_DATE_WARNING = "⚠️ 注意：実行日とデータ最新日が異なります。新規買いは慎重判断。"
EXPECTANCY_CAVEAT = "⚠️ 期待値は現Top2000母集団ベース(生存者バイアスあり)。参考情報です。"
JPHOLIDAY_WARNING = "⚠️ jpholiday未導入のため、日本の祝日判定が不完全です。祝日に偽のデータ異常通知が出る可能性があります。"

# 時刻・日付判定はマシンのローカル時計ではなくJST基準に統一する。
JST = ZoneInfo("Asia/Tokyo")


def now_jst() -> datetime:
    return datetime.now(JST)


def jpholiday_available() -> bool:
    try:
        import jpholiday  # noqa: F401

        return True
    except ImportError:
        return False

STEPS = [
    ("Top2000日足更新", [sys.executable, "build_top2000_universe.py"]),
    ("Easy Trend評価生成", [sys.executable, "generate_today_easy_trend_evaluation.py"]),
    ("過去類似期待値生成", [sys.executable, "analyze_easy_trend_historical_expectancy.py"]),
    ("期待値反映のため評価再生成", [sys.executable, "generate_today_easy_trend_evaluation.py"]),
    ("Aggressiveレポート生成", [sys.executable, "generate_today_easy_trend_aggressive.py"]),
]

HERO_THEMES = {
    "285A": "メモリ・半導体本命",
    "8035": "メモリ・半導体本命",
    "6525": "メモリ・半導体本命",
    "6857": "メモリ・半導体本命",
    "6146": "メモリ・半導体本命",
    "7735": "メモリ・半導体本命",
    "4062": "AI基板・半導体周辺",
    "6723": "AI基板・半導体周辺",
    "6963": "AI基板・半導体周辺",
    "6707": "AI基板・半導体周辺",
    "5801": "データセンター・電線・インフラ",
    "5803": "データセンター・電線・インフラ",
    "5802": "データセンター・電線・インフラ",
    "1942": "データセンター・電線・インフラ",
    "1951": "データセンター・電線・インフラ",
    "6501": "データセンター・電線・インフラ",
    "6976": "電子部品・AIサーバー周辺",
    "6762": "電子部品・AIサーバー周辺",
    "6981": "電子部品・AIサーバー周辺",
    "6594": "電子部品・AIサーバー周辺",
    "8136": "成長・テーマ株",
    "7011": "成長・テーマ株",
    "7012": "成長・テーマ株",
    "7013": "成長・テーマ株",
}

REQUIRED_HERO_CODES = [
    "285A",
    "8035",
    "6525",
    "6857",
    "6146",
    "7735",
    "4062",
    "5803",
    "5801",
    "6976",
    "6762",
    "6981",
    "8136",
    "7011",
    "7012",
    "7013",
]

MOBILE_REQUIRED_CODES = ["285A", "8035", "6525", "6857", "6146", "7735"]
SHORT_NAMES = {
    "285A": "キオクシア",
    "8035": "東エレク",
    "6525": "KOKUSAI",
    "6857": "アドテスト",
    "6146": "ディスコ",
    "7735": "SCREEN",
    "6976": "太陽誘電",
}


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Easy Trend Bot v2を日次実行しSlack通知します。")
    p.add_argument("--skip-run", action="store_true", help="既存の最新出力を使い、Bot生成コマンドを実行しません。")
    p.add_argument("--no-slack", action="store_true", help="Slack通知を行わず、レポート保存だけ行います。")
    return p.parse_args()


def setup_logging() -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    handlers: list[logging.Handler] = [logging.FileHandler(LOG_PATH, encoding="utf-8")]
    if sys.stdout.isatty():
        handlers.append(logging.StreamHandler(sys.stdout))
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=handlers,
    )


def urlopen_context() -> ssl.SSLContext | None:
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return None


def load_dotenv(path: Path = PROJECT_DIR / ".env") -> None:
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def run_steps(skip_run: bool) -> None:
    if skip_run:
        logging.info("skip-run指定のためBot生成コマンドをスキップします。")
        return
    for name, cmd in STEPS:
        logging.info("step start: %s", name)
        proc = subprocess.run(cmd, cwd=PROJECT_DIR, text=True, capture_output=True, check=False)
        if proc.stdout:
            logging.info("step stdout [%s]: %s", name, proc.stdout.strip()[-4000:])
        if proc.stderr:
            logging.warning("step stderr [%s]: %s", name, proc.stderr.strip()[-4000:])
        if proc.returncode != 0:
            raise RuntimeError(f"{name} failed with exit code {proc.returncode}")
        logging.info("step done: %s", name)


_JPHOLIDAY_WARNED = False


def is_jp_market_closed(day: date) -> bool:
    global _JPHOLIDAY_WARNED
    if day.weekday() >= 5:
        return True
    if (day.month, day.day) in {(1, 1), (1, 2), (1, 3), (12, 31)}:
        return True
    try:
        import jpholiday

        return bool(jpholiday.is_holiday(day))
    except ImportError:
        if not _JPHOLIDAY_WARNED:
            logging.warning("jpholiday未導入のため祝日判定は土日・年末年始のみです。pip install jpholiday を推奨します。")
            _JPHOLIDAY_WARNED = True
        return False
    except Exception:
        return False


def previous_market_day(day: date) -> date:
    current = day - timedelta(days=1)
    while is_jp_market_closed(current):
        current -= timedelta(days=1)
    return current


def data_ready_hour() -> int:
    raw = os.environ.get(DATA_READY_HOUR_ENV, "")
    try:
        return int(raw) if raw.strip() else DEFAULT_DATA_READY_HOUR
    except ValueError:
        logging.warning("%s=%r を解釈できないため既定の%d時を使います。", DATA_READY_HOUR_ENV, raw, DEFAULT_DATA_READY_HOUR)
        return DEFAULT_DATA_READY_HOUR


def expected_latest_data_date(run_dt: datetime | None = None) -> date:
    """期待する最新データ日。

    当日が日本市場の営業日で、実行時刻がデータ確定時刻(既定17時JST)以降なら当日を期待する。
    それ以前の時刻・休場日は直近の前営業日を期待する。
    run_dt未指定時はJST現在時刻を使う(ローカル時計のタイムゾーンに依存しない)。
    """
    dt = run_dt or now_jst()
    day = dt.date()
    if not is_jp_market_closed(day) and dt.hour >= data_ready_hour():
        return day
    return previous_market_day(day)


def latest_data_status(run_dt: datetime | None = None) -> dict[str, object]:
    daily = pd.read_csv(DAILY_CSV, dtype={"code": str}, parse_dates=["date"])
    latest = daily["date"].max().normalize()
    latest_rows = daily[daily["date"].eq(latest)]
    expected = expected_latest_data_date(run_dt)
    is_stale = latest.date() < expected
    rows_ok = int(len(latest_rows)) >= MIN_NOTIFY_LATEST_ROWS
    latest_codes = set(latest_rows["code"].astype(str))
    missing_critical = [c for c in CRITICAL_CODES if c not in latest_codes]
    if is_stale:
        update_note = f"データ未更新: 期待{expected.isoformat()}に対して最新{latest.date().isoformat()}"
    elif not rows_ok:
        update_note = f"最新日銘柄数不足: {len(latest_rows)}件 < {MIN_NOTIFY_LATEST_ROWS}件(部分取得の疑い)"
    else:
        update_note = "最新データ更新済み"
    status = {
        "latest": latest,
        "expected_latest": expected,
        "is_stale": is_stale,
        "rows_ok": rows_ok,
        "target_codes": int(daily["code"].nunique()),
        "latest_rows": int(len(latest_rows)),
        "missing_critical": missing_critical,
        "has_285A": "285A" in latest_codes,
        "has_8035": "8035" in latest_codes,
        "jpholiday_available": jpholiday_available(),
        "update_note": update_note,
    }
    logging.info(
        "data status: latest_data_date=%s expected_data_date=%s latest_rows=%d is_stale=%s rows_ok=%s missing_critical=%s",
        latest.date().isoformat(),
        expected.isoformat(),
        int(len(latest_rows)),
        is_stale,
        rows_ok,
        ",".join(missing_critical) or "-",
    )
    if missing_critical:
        logging.warning("重要銘柄が最新日に存在しません: %s", ", ".join(missing_critical))
    return status


def json_safe_status_value(value: object) -> object:
    if isinstance(value, pd.Timestamp):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return value


def read_outputs(latest: pd.Timestamp) -> dict[str, object]:
    date_s = latest.date().isoformat()
    paths = {
        "evaluation_csv": OUT_DIR / f"today_easy_trend_evaluation_{date_s}.csv",
        "aggressive_csv": OUT_DIR / f"today_easy_trend_aggressive_{date_s}.csv",
        "expectancy_csv": OUT_DIR / f"easy_trend_historical_expectancy_{date_s}.csv",
        "theme_md": OUT_DIR / f"easy_trend_theme_ranking_{date_s}.md",
        "evaluation_md": OUT_DIR / f"today_easy_trend_evaluation_{date_s}.md",
        "aggressive_md": OUT_DIR / f"today_easy_trend_aggressive_{date_s}.md",
        "expectancy_md": OUT_DIR / f"easy_trend_historical_expectancy_{date_s}.md",
    }
    missing = [str(p) for p in paths.values() if not p.exists()]
    if missing:
        raise FileNotFoundError("missing output files: " + ", ".join(missing))
    evaluation = pd.read_csv(paths["evaluation_csv"], dtype={"code": str})
    aggressive = pd.read_csv(paths["aggressive_csv"], dtype={"code": str})
    expectancy = pd.read_csv(paths["expectancy_csv"], dtype={"code": str})
    return {
        "paths": paths,
        "evaluation": evaluation,
        "aggressive": aggressive,
        "expectancy": expectancy,
        "theme_md": paths["theme_md"].read_text(encoding="utf-8"),
    }


def safe_float(value: object, default: float = 0.0) -> float:
    try:
        if value is None or pd.isna(value):
            return default
        return float(value)
    except Exception:
        return default


def pct(value: object, digits: int = 2) -> str:
    try:
        if value is None or pd.isna(value):
            return "-"
        return f"{float(value):.{digits}f}%"
    except Exception:
        return "-"


def num(value: object, digits: int = 0) -> str:
    try:
        if value is None or pd.isna(value):
            return "-"
        return f"{float(value):,.{digits}f}"
    except Exception:
        return "-"


def is_bad(row: pd.Series) -> bool:
    text = " ".join(str(row.get(c, "")) for c in ["risk_reason", "aggressive_reason", "one_line_judgement"])
    return (
        str(row.get("action", "")) in {"avoid", "excluded_inverse_etf"}
        or str(row.get("v2_action", "")) in {"avoid", "excluded_inverse_etf", "leveraged_etf_watch", "special_watch", "theme_etf_watch"}
        or str(row.get("final_grade", "")) == "X"
        or str(row.get("risk_grade", "")) in {"Avoid", "Risk Avoid"}
        or "DANGER" in text
    )


def is_etf(row: pd.Series) -> bool:
    return str(row.get("instrument_type", "")) != "individual_stock" or str(row.get("v2_action", "")) == "theme_etf_watch"


def long_upper(row: pd.Series) -> bool:
    return "長い上ヒゲ" in str(row.get("risk_reason", ""))


def lot_text(close: float, max_loss: int, stop_pct: float) -> str:
    label, _, _ = fixed_stop_lot(close, max_loss, stop_pct)
    return label


def is_monster_row(row: pd.Series | dict[str, object]) -> bool:
    get = row.get if hasattr(row, "get") else row.__getitem__
    return str(get("aggressive_action") or "") == "monster_buy_candidate"


def lot_plan(row: pd.Series, monster: bool = False, risk_tier: int = 0) -> dict[str, str]:
    close = safe_float(row.get("close"))
    stop = MONSTER_STOP_PCT if monster else TREND_STOP_PCT
    take = MONSTER_TAKE_PCT if monster else TREND_TAKE_PCT
    losses = RISK_TIER_LOSSES.get(risk_tier, RISK_TIER_LOSSES[0])
    return {
        "close": num(close),
        "stop_line": num(close * (1 - stop)),
        "take_profit_line": num(close * (1 + take)),
        "lot_10k": lot_text(close, losses["normal"], stop),
        "lot_20k": lot_text(close, losses["main"], stop),
        "lot_30k": lot_text(close, losses["monster"], stop),
    }


def classify_aggressive(row: pd.Series) -> str:
    """分類はaggressive_actionのみを正とする。通知側で独自条件による昇格はしない。"""
    return {
        "monster_buy_candidate": "Monster Trend Candidate",
        "aggressive_buy_candidate": "Aggressive Buy Candidate",
        "aggressive_watch": "Aggressive Watch",
        "aggressive_no_trade": "Aggressive No Trade",
        "exclude": "対象外",
    }.get(str(row.get("aggressive_action", "")), "対象外")


def buy_judgement(row: pd.Series) -> str:
    """買い候補の正はaggressive_action。通知側の追加条件は降格(安全側)のみに使う。"""
    action = str(row.get("aggressive_action", ""))
    if action in BUY_ACTIONS:
        if (
            is_bad(row)
            or long_upper(row)
            or str(row.get("risk_grade")) in {"High", "Avoid", "Risk Avoid"}
        ):
            return "買わない"
        return "買い候補"
    if (
        str(row.get("risk_grade")) in {"High", "Avoid", "Risk Avoid"}
        or is_bad(row)
        or long_upper(row)
        or str(row.get("timing_grade")) == "D"
        or str(row.get("trend_grade")) not in {"S", "A"}
        or safe_float(row.get("ma25_deviation_pct")) >= 25
    ):
        return "買わない"
    return "監視"


def buying_condition(row: pd.Series) -> str:
    conditions = []
    if str(row.get("trend_grade")) not in {"S", "A"}:
        conditions.append("Trend A/Sへ回復")
    if str(row.get("timing_grade")) not in {"S", "A"}:
        conditions.append("Timing A/Sへ改善")
    if str(row.get("risk_grade")) != "Low":
        conditions.append("Risk Lowへ改善")
    if long_upper(row):
        conditions.append("長い上ヒゲを否定")
    if safe_float(row.get("ma25_deviation_pct")) >= 25:
        conditions.append("25日線乖離の縮小")
    if safe_float(row.get("pf_20d")) < 1.5:
        conditions.append("PF 1.5以上")
    if str(row.get("expectancy_grade")) not in {"S", "A", "B"}:
        conditions.append("Expectancy B以上")
    conditions.append("Aggressive BuyまたはMonster発生")
    return " / ".join(dict.fromkeys(conditions))


def merge_frames(evaluation: pd.DataFrame, aggressive: pd.DataFrame, expectancy: pd.DataFrame | None = None) -> pd.DataFrame:
    out = evaluation.copy()
    if expectancy is not None and not expectancy.empty:
        add_cols = [
            "code",
            "pullback_from_high20_pct",
            "value_ratio",
            "volume_ratio",
            "ma75_deviation_pct",
        ]
        extra = expectancy[[c for c in add_cols if c in expectancy.columns]].drop_duplicates("code")
        out = out.merge(extra, on="code", how="left", suffixes=("", "_expectancy"))
        for col in ["pullback_from_high20_pct", "value_ratio", "volume_ratio", "ma75_deviation_pct"]:
            alt = f"{col}_expectancy"
            if alt in out.columns:
                if col in out.columns:
                    out[col] = out[col].where(out[col].notna(), out[alt])
                else:
                    out[col] = out[alt]
                out = out.drop(columns=[alt])
    agg_cols = [
        "code",
        "aggressive_grade",
        "aggressive_action",
        "aggressive_reason",
        "aggressive_lot_10k",
        "aggressive_lot_20k",
    ]
    out = out.merge(aggressive[[c for c in agg_cols if c in aggressive.columns]], on="code", how="left")
    out["classification"] = out.apply(classify_aggressive, axis=1)
    out["judgement"] = out.apply(buy_judgement, axis=1)
    out["buy_condition"] = out.apply(buying_condition, axis=1)
    return out


def market_stats() -> dict[str, object]:
    daily = pd.read_csv(DAILY_CSV, dtype={"code": str}, parse_dates=["date"])
    latest = daily["date"].max().normalize()
    dates = sorted(daily["date"].dropna().unique())
    prev = pd.Timestamp(dates[-2]) if len(dates) >= 2 else latest
    latest_df = daily[daily["date"].eq(latest)].copy()
    wide = daily[daily["date"].isin([prev, latest])].sort_values(["code", "date"])
    rets = []
    for _, g in wide.groupby("code", sort=False):
        if len(g) == 2:
            rets.append((float(g.iloc[1]["close"]) / float(g.iloc[0]["close"]) - 1) * 100)
    ret_s = pd.Series(rets, dtype="float64")
    return {
        "latest_rows": int(len(latest_df)),
        "ret_up_pct": float((ret_s > 0).mean() * 100) if len(ret_s) else 0,
        "ret_down_pct": float((ret_s < 0).mean() * 100) if len(ret_s) else 0,
        "intraday_up_pct": float((latest_df["close"] > latest_df["open"]).mean() * 100),
        "intraday_down_pct": float((latest_df["close"] < latest_df["open"]).mean() * 100),
        "ret_mean_pct": float(ret_s.mean()) if len(ret_s) else 0,
        "ret_median_pct": float(ret_s.median()) if len(ret_s) else 0,
    }


def load_market_regime() -> dict[str, dict[str, object]]:
    path = DEFAULT_INDICES
    if not path.is_absolute():
        path = PROJECT_DIR / path
    if not path.exists():
        return {}
    try:
        return market_regime(pd.read_csv(path, parse_dates=["date"]))
    except Exception as exc:
        logging.warning("market_regime load failed: %s", exc)
        return {}


def market_regime_text(regime: dict[str, dict[str, object]]) -> str:
    def one(key: str, fallback: str) -> str:
        item = regime.get(key, {}) or {}
        label = str(item.get("label") or fallback)
        above = item.get("above_ma25")
        slope = item.get("ma25_slope_positive")
        if above is None:
            pos = "25MA不明"
        else:
            pos = "25MA上" if above else "25MA下"
        arrow = "📈" if slope is True else "📉" if slope is False else "?"
        return f"{label} {pos} {arrow}"

    return f"{one('topix', 'TOPIX')} / {one('nikkei', '日経')}"


def market_regime_weak(regime: dict[str, dict[str, object]]) -> bool:
    topix = regime.get("topix", {}) or {}
    nikkei = regime.get("nikkei", {}) or {}
    return topix.get("above_ma25") is False and nikkei.get("above_ma25") is False


def risk_tier_payload() -> dict[str, object]:
    tier, reason = current_risk_tier(FORWARD_LOG)
    previous = None
    if RISK_TIER_STATE.exists():
        try:
            previous = int(json.loads(RISK_TIER_STATE.read_text(encoding="utf-8")).get("tier"))
        except Exception:
            previous = None
    return {"tier": tier, "reason": reason, "previous_tier": previous}


def save_risk_tier_state(tier_info: dict[str, object]) -> None:
    RISK_TIER_STATE.parent.mkdir(parents=True, exist_ok=True)
    RISK_TIER_STATE.write_text(
        json.dumps({"tier": tier_info.get("tier"), "updated_at": now_jst().isoformat()}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def risk_tier_line(tier_info: dict[str, object]) -> str:
    tier = int(tier_info.get("tier", 0) or 0)
    reason = str(tier_info.get("reason", "実績蓄積中 0/20件"))
    line = f"🎚️ リスクTier: {tier}({reason})"
    prev = tier_info.get("previous_tier")
    if prev is not None and int(prev) != tier:
        line += f"\n🎚️ Tier変更: {int(prev)} → {tier}({reason})"
    return line


def theme_summary(theme_md: str) -> dict[str, object]:
    rows = []
    for line in theme_md.splitlines():
        if not line.startswith("| ") or line.startswith("| theme") or line.startswith("| ---"):
            continue
        parts = [p.strip() for p in line.strip("|").split("|")]
        if len(parts) >= 7:
            rows.append({"theme": parts[0], "avg_score": parts[2], "sa_count": parts[6], "top": parts[7] if len(parts) > 7 else ""})
    strong = [r for r in rows if r.get("sa_count") not in {"0", "-", ""}]
    semi = next((r for r in rows if r["theme"] == "半導体"), None)
    memory = next((r for r in rows if r["theme"] == "メモリ"), None)
    ai = [r for r in rows if r["theme"] in {"AI", "データセンター"}]
    return {"rows": rows, "strong": strong, "semi": semi, "memory": memory, "ai_dc": ai}


def row_record(row: pd.Series, risk_tier: int = 0) -> dict[str, object]:
    return {
        "code": row.get("code"),
        "name": row.get("name"),
        "close": safe_float(row.get("close")),
        "classification": row.get("classification"),
        "judgement": row.get("judgement"),
        "trend_grade": row.get("trend_grade"),
        "easy_grade": row.get("easy_grade"),
        "timing_grade": row.get("timing_grade"),
        "theme_grade": row.get("theme_grade"),
        "risk_grade": row.get("risk_grade"),
        "expectancy_grade": row.get("expectancy_grade"),
        "pf_20d": safe_float(row.get("pf_20d")),
        "plus10_rate": safe_float(row.get("plus10_rate")),
        "minus8_rate": safe_float(row.get("minus8_rate")),
        "avg_return_20d": safe_float(row.get("avg_return_20d")),
        "avg_return_40d": safe_float(row.get("avg_return_40d")),
        "ma25_deviation_pct": safe_float(row.get("ma25_deviation_pct")),
        "pullback_from_high20_pct": safe_float(row.get("pullback_from_high20_pct")),
        "volume_ratio": safe_float(row.get("volume_ratio")),
        "value_ratio": safe_float(row.get("value_ratio")),
        "risk_reason": row.get("risk_reason", "-"),
        "long_upper": long_upper(row),
        "buy_condition": row.get("buy_condition", "-"),
        "aggressive_action": row.get("aggressive_action", ""),
        "aggressive_grade": row.get("aggressive_grade", ""),
        "lot_plan": lot_plan(row, is_monster_row(row), risk_tier),
    }


JUDGEMENT_ORDER = {"買い候補": 0, "監視": 1, "買わない": 2}


def judgement_sort_key(value: object) -> int:
    return JUDGEMENT_ORDER.get(str(value), 9)


def make_report(merged: pd.DataFrame, latest: pd.Timestamp, status: dict[str, object], paths: dict[str, Path], theme_md: str) -> tuple[str, dict[str, object]]:
    stats = market_stats()
    regime = load_market_regime()
    tier_info = risk_tier_payload()
    risk_tier = int(tier_info["tier"])
    themes = theme_summary(theme_md)
    # 買い候補の母集団はaction基準。judgementはそこからの安全側降格のみ。
    action_buy = merged[merged["aggressive_action"].isin(BUY_ACTIONS)]
    buy = merged[merged["judgement"].eq("買い候補")].copy()
    demoted = action_buy[~action_buy["code"].isin(set(buy["code"]))]
    watch = merged[merged["judgement"].eq("監視")].copy()
    no_buy = merged[merged["judgement"].eq("買わない")].copy()
    aggressive_watch = merged[merged["aggressive_action"].eq("aggressive_watch")]
    aggressive_no_trade = merged[merged["aggressive_action"].eq("aggressive_no_trade")]
    monster = merged[merged["aggressive_action"].eq("monster_buy_candidate")]

    trend_sa = merged[
        merged["trend_grade"].isin(["S", "A"])
        & ~merged.apply(is_bad, axis=1)
        & ~merged.apply(is_etf, axis=1)
    ].copy()
    trend_sa["focus_score"] = (
        trend_sa["pf_20d"].map(safe_float)
        + trend_sa["plus10_rate"].map(safe_float) / 100
        + trend_sa["easy_trend_score"].map(safe_float) / 100
    )
    trend_sa["judgement_rank"] = trend_sa["judgement"].map(judgement_sort_key)
    trend_sa = trend_sa.sort_values(["judgement_rank", "focus_score"], ascending=[True, False]).head(30)

    hero = merged[merged["code"].isin(HERO_THEMES)].copy()
    missing_heroes = [code for code in REQUIRED_HERO_CODES if code not in set(hero["code"])]
    hero["hero_theme"] = hero["code"].map(HERO_THEMES)
    hero["long_upper"] = hero.apply(long_upper, axis=1)
    hero["judgement_rank"] = hero["judgement"].map(judgement_sort_key)
    hero = hero.sort_values(["judgement_rank", "code"])

    high_watch = pd.concat(
        [
            watch[watch["trend_grade"].isin(["S", "A"])],
            hero[hero["judgement"].eq("監視")],
            no_buy[(no_buy["pf_20d"].map(safe_float) >= 1.5) | (no_buy["expectancy_grade"].isin(["S", "A", "B"]))],
        ],
        ignore_index=True,
    ).drop_duplicates("code")
    high_watch = high_watch[~high_watch.apply(is_etf, axis=1)].copy()

    def candidate_line(r: pd.Series) -> str:
        return (
            f"{r.code}\t{r['name']}\t{r.classification}\t{r.trend_grade}\t{r.theme_grade}\t"
            f"{r.timing_grade}\t{r.risk_grade}\t{r.expectancy_grade}\t{safe_float(r.pf_20d):.2f}\t"
            f"{pct(r.plus10_rate)}\t{pct(r.minus8_rate)}\t{r.judgement}"
        )

    def buy_lot_line(r: pd.Series) -> str:
        plan = lot_plan(r, is_monster_row(r), risk_tier)
        return (
            f"* {r.code} {r['name']}: 現在値 {plan['close']} / 損切り {plan['stop_line']} / "
            f"利確 {plan['take_profit_line']} / 1万円 {plan['lot_10k']} / "
            f"2万円 {plan['lot_20k']} / 3万円 {plan['lot_30k']}"
        )

    def hero_line(r: pd.Series) -> str:
        danger = "あり" if is_bad(r) or str(r.get("risk_grade")) == "High" else "なし"
        upper = "あり" if long_upper(r) else "なし"
        return (
            f"{r.get('code')}\t{r.get('name')}\t{r.get('hero_theme')}\t{r.get('trend_grade')}\t{r.get('timing_grade')}\t"
            f"{r.get('risk_grade')}\t{r.get('expectancy_grade')}\t{safe_float(r.get('pf_20d')):.2f}\t"
            f"{pct(r.get('plus10_rate'))}\t{pct(r.get('minus8_rate'))}\t{pct(r.get('avg_return_20d'))}\t"
            f"{pct(r.get('avg_return_40d'))}\t{pct(r.get('ma25_deviation_pct'))}\t{pct(r.get('pullback_from_high20_pct'))}\t"
            f"{safe_float(r.get('volume_ratio')):.2f}\t{safe_float(r.get('value_ratio')):.2f}\t{danger}\t{upper}\t"
            f"{r.get('classification')}\t{r.get('judgement')}\t{r.get('buy_condition')}"
        )

    generated = "\n".join(f"* {label}: `{path}`" for label, path in paths.items() if path.exists())
    strong_themes = ", ".join(f"{r['theme']}(S/A {r['sa_count']})" for r in themes["strong"]) or "なし"
    semi = themes["semi"] or {"avg_score": "-", "sa_count": "0", "top": "-"}
    memory = themes["memory"] or {"avg_score": "-", "sa_count": "0", "top": "-"}
    ai_dc = " / ".join(f"{r['theme']}: score {r['avg_score']}, S/A {r['sa_count']}" for r in themes["ai_dc"]) or "-"

    buy_lines = [candidate_line(r) for _, r in buy.head(20).iterrows()]
    buy_lot_lines = [buy_lot_line(r) for _, r in buy.head(20).iterrows()]
    trend_lines = [candidate_line(r) for _, r in trend_sa.iterrows()]
    high_watch_lines = [f"* {r.code} {r['name']}: {r.classification}, Trend {r.trend_grade}, Risk {r.risk_grade}, Exp {r.expectancy_grade}, PF {safe_float(r.pf_20d):.2f}, 条件: {r.buy_condition}" for _, r in high_watch.head(20).iterrows()]
    hero_lines = [hero_line(r) for _, r in hero.iterrows()]
    no_buy_lines = [
        f"* {r.code} {r['name']}: {r.classification}, Risk {r.risk_grade}, {r.get('risk_reason', '-')}"
        for _, r in no_buy[
            (no_buy["risk_grade"].eq("High"))
            | (no_buy["action"].eq("avoid"))
            | (no_buy["ma25_deviation_pct"].map(safe_float) >= 25)
            | (no_buy.apply(long_upper, axis=1))
            | (no_buy["pf_20d"].map(safe_float) >= 1.5)
        ].head(20).iterrows()
    ]
    demoted_note = (
        "\n※ 安全フィルタによる降格: "
        + ", ".join(f"{r.code}({r.get('risk_grade', '-')})" for _, r in demoted.iterrows())
        + " はaction上は買い候補だがRisk/足型悪化のため除外"
        if len(demoted)
        else ""
    )
    buy_section = (
        "コード\t銘柄名\t分類\tTrend\tTheme\tTiming\tRisk\tExpectancy\tPF\t+10%率\t-8%率\t判断\n"
        + "\n".join(buy_lines)
        + "\n\nロット計算（株数=最大損失額÷買値÷損切り率。単元未満株前提。損切り率は通常15%/Monster20%）\n"
        + "\n".join(buy_lot_lines)
        + "\n\n"
        + FINAL_CHECKLIST
        + "\n"
        + EXPECTANCY_CAVEAT
        + demoted_note
        if buy_lines
        else "* 今日買ってよい銘柄：なし\n* 理由：Aggressive Buyなし / Monsterなし / Risk High・avoid・Timing悪化など" + demoted_note
    )
    high_watch_section = "\n".join(high_watch_lines) if high_watch_lines else "* 監視上位候補：なし"
    hero_section = "\n".join(hero_lines)
    missing_hero_section = "* 欠落銘柄：" + ", ".join(missing_heroes) if missing_heroes else ""
    no_buy_section = "\n".join(no_buy_lines) if no_buy_lines else "* 買わない候補：なし"
    trend_section = "\n".join(trend_lines) if trend_lines else "該当なし"

    run_day = now_jst().date()
    date_mismatch_note = f"\n{DATA_DATE_WARNING}" if latest.date() != run_day else ""
    missing_critical = status.get("missing_critical") or []
    critical_note = f"\n* ⚠️ 重要銘柄が最新日に欠落：{', '.join(missing_critical)}" if missing_critical else ""
    jpholiday_note = f"\n* {JPHOLIDAY_WARNING}" if not jpholiday_available() else ""
    report = f"""【Easy Trend Bot】{latest.date().isoformat()} 日本株日次レポート{date_mismatch_note}

## 1. データ更新状況

* 最新日：{latest.date().isoformat()}（期待日：{status.get('expected_latest', '-')}）
* Top2000対象銘柄数：{status['target_codes']}
* 最新日データ件数：{status['latest_rows']}
* 更新メモ：{status['update_note']}{critical_note}{jpholiday_note}
* 生成ファイル：
{generated}
* 実行時刻：{now_jst().strftime('%Y-%m-%d %H:%M:%S')} JST

## 2. 市場環境

* 日本株全体：前日比上昇 {pct(stats['ret_up_pct'])} / 下落 {pct(stats['ret_down_pct'])}。平均 {pct(stats['ret_mean_pct'])}、中央値 {pct(stats['ret_median_pct'])}
* 市場レジーム：{market_regime_text(regime)}
{"* ⚠️ 市場レジーム弱含み。新規買いは特に慎重に。" if market_regime_weak(regime) else ""}
* 値上がり銘柄比率：{pct(stats['ret_up_pct'])}
* 値下がり銘柄比率：{pct(stats['ret_down_pct'])}
* 陽線比率：{pct(stats['intraday_up_pct'])}
* 陰線比率：{pct(stats['intraday_down_pct'])}
* 強いテーマ：{strong_themes}
* {risk_tier_line(tier_info).replace(chr(10), chr(10) + '* ')}
* 弱いテーマ：S/A銘柄数が0のテーマが中心
* 半導体テーマ：score {semi['avg_score']}、S/A {semi['sa_count']}、上位 {semi['top']}
* メモリテーマ：score {memory['avg_score']}、S/A {memory['sa_count']}、上位 {memory['top']}
* AI / データセンター関連：{ai_dc}
* コメント：Bot出力優先。半導体・メモリはTheme Sの主役銘柄があっても、テーマ内S/A数が戻るまでは復活確認待ち。

## 3. Aggressive判定（action基準）

* Buy件数（Monster含む）：{len(action_buy)}
* うちMonster件数：{len(monster)}
* Watch件数：{len(aggressive_watch)}
* No Trade件数：{len(aggressive_no_trade)}
* 通知上の買い候補（安全フィルタ後）：{len(buy)}件{'（' + str(len(demoted)) + '件を安全フィルタで降格）' if len(demoted) else ''}
* 今日の実弾候補：{', '.join(buy['code'].head(10).tolist()) if len(buy) else 'なし'}

## 4. 今日買える候補

{buy_section}

## 5. 監視上位候補

{high_watch_section}

## 6. 主役級銘柄ウォッチ

コード\t銘柄名\t主役テーマ\tTrend\tTiming\tRisk\tExpectancy\tPF\t+10%率\t-8%率\t20日\t40日\t25日線乖離\t高値押し率\t出来高倍率\t売買代金倍率\t危険\t上ヒゲ\t状態\t判断\t買うなら条件
{hero_section}
{missing_hero_section}

## 7. 買わない候補

{no_buy_section}

## 8. Trend Grade S/A 銘柄

コード\t銘柄名\t分類\tTrend\tTheme\tTiming\tRisk\tExpectancy\tPF\t+10%率\t-8%率\t判断
{trend_section}

## 9. 最終結論

* 今日買ってよい銘柄：{', '.join(buy['code'].head(20).tolist()) if len(buy) else 'なし'}
* 監視だけする銘柄：{', '.join(high_watch['code'].head(20).tolist()) if len(high_watch) else 'なし'}
* 買ってはいけない銘柄：{', '.join(no_buy['code'].head(20).tolist()) if len(no_buy) else 'なし'}
* 明日以降に確認する条件：Aggressive Buy / Monster発生、Risk Low、長い上ヒゲ否定、Trend A/S、Timing A/S、PF 1.5以上、Expectancy B以上
* 今日の判断：{'買い候補あり（TradingView確認後に判断）' if len(buy) else 'ノートレ'}
* {EXPECTANCY_CAVEAT}
"""

    payload = {
        "date": latest.date().isoformat(),
        "status": {k: json_safe_status_value(v) for k, v in status.items()},
        "market": stats,
        "market_regime": regime,
        "risk_tier": tier_info,
        "themes": themes,
        "counts": {
            "aggressive_buy": len(action_buy),
            "monster": len(monster),
            "aggressive_watch": len(aggressive_watch),
            "aggressive_no_trade": len(aggressive_no_trade),
            "buy_after_safety": len(buy),
            "demoted_by_safety": len(demoted),
        },
        "buy_candidates": [row_record(r, risk_tier) for _, r in buy.iterrows()],
        "demoted_by_safety": [
            row_record(r, risk_tier) | {"reason": str(r.get("risk_reason") or r.get("risk_grade") or "-")}
            for _, r in demoted.iterrows()
        ],
        "watch_candidates": [row_record(r, risk_tier) for _, r in high_watch.iterrows()],
        "hero_watch": [row_record(r, risk_tier) | {"hero_theme": r.get("hero_theme")} for _, r in hero.iterrows()],
        "no_buy": [row_record(r, risk_tier) for _, r in no_buy.head(100).iterrows()],
        "trend_sa": [row_record(r, risk_tier) for _, r in trend_sa.iterrows()],
        "missing_heroes": missing_heroes,
    }
    return report, payload



def short_name(row: dict[str, object]) -> str:
    code = str(row.get("code", ""))
    name = SHORT_NAMES.get(code) or str(row.get("name", ""))
    return f"{code} {name}".strip()


def grade_ok(value: object, allowed: set[str]) -> bool:
    return str(value) in allowed


def mobile_bad(row: dict[str, object]) -> bool:
    text = " ".join(str(row.get(k, "")) for k in ["risk_reason", "judgement", "classification"])
    return (
        str(row.get("risk_grade")) in {"High", "Avoid", "Risk Avoid"}
        or bool(row.get("long_upper"))
        or "DANGER" in text
        or "avoid" in text.lower()
        or safe_float(row.get("ma25_deviation_pct")) >= 25
    )


def expectancy_ok(row: dict[str, object]) -> bool:
    return grade_ok(row.get("expectancy_grade"), {"S", "A", "B"})


def hero_mobile_bucket(row: dict[str, object]) -> str:
    if mobile_bad(row):
        return "no_buy"
    trend_ok = grade_ok(row.get("trend_grade"), {"S", "A"})
    timing_ok = grade_ok(row.get("timing_grade"), {"S", "A"})
    risk_low = str(row.get("risk_grade")) == "Low"
    pf_ok = safe_float(row.get("pf_20d")) >= 1.5
    exp_ok = expectancy_ok(row)
    if trend_ok and timing_ok and risk_low and pf_ok and exp_ok:
        return "near_buy"
    if risk_low and (pf_ok or exp_ok):
        return "top_watch"
    return "wait"


def prioritized_heroes(rows: list[dict[str, object]]) -> list[dict[str, object]]:
    priority = {code: i for i, code in enumerate(MOBILE_REQUIRED_CODES)}
    return sorted(
        rows,
        key=lambda r: (
            priority.get(str(r.get("code")), 100),
            -safe_float(r.get("pf_20d")),
            str(r.get("code")),
        ),
    )


def limited_names(rows: list[dict[str, object]], limit: int) -> str:
    if not rows:
        return "なし"
    names = [short_name(r) for r in prioritized_heroes(rows)]
    shown = names[:limit]
    if len(names) > limit:
        shown.append(f"ほか{len(names) - limit}件")
    return ", ".join(shown)


def mobile_theme_status(theme: dict[str, object] | None) -> str:
    if not theme:
        return "復活待ち"
    try:
        sa = int(str(theme.get("sa_count", "0")).replace(",", ""))
    except Exception:
        sa = 0
    return "復活兆候" if sa > 0 else "復活待ち"


def mobile_market_label(market: dict[str, object]) -> str:
    up = safe_float(market.get("ret_up_pct"))
    down = safe_float(market.get("ret_down_pct"))
    mean = safe_float(market.get("ret_mean_pct"))
    if down > up and mean < 0:
        return "弱め"
    if up > down and mean > 0:
        return "強め"
    return "まちまち"


def mobile_action_label(payload: dict[str, object], near_buy_count: int) -> tuple[str, str]:
    buy_candidates = payload.get("buy_candidates", []) or []
    monster_buy = [r for r in buy_candidates if is_monster_row(r)]
    counts = payload.get("counts", {}) or {}
    watch_count = int(counts.get("aggressive_watch", 0) or 0)
    if monster_buy:
        return "買い候補あり（TV確認後に判断）", "Monster候補あり(要確認)"
    if buy_candidates:
        return "買い候補あり（TV確認後に判断）", "買い候補あり(要確認)"
    if watch_count > 0 or near_buy_count > 0:
        return "監視", "監視のみ"
    return "ノートレ", "ノートレ"


def buy_candidate_block(rows: list[dict[str, object]]) -> str:
    if not rows:
        return "なし"
    lines: list[str] = []
    for i, row in enumerate(rows[:3], start=1):
        plan = row.get("lot_plan", {}) or {}
        lines.extend(
            [
                f"{i}) {short_name(row)}",
                f"分類：{row.get('classification', '-')}",
                "Trend/Theme/Timing/Risk："
                f"{row.get('trend_grade', '-')}/{row.get('theme_grade', '-')}/{row.get('timing_grade', '-')}/{row.get('risk_grade', '-')}",
                f"PF：{safe_float(row.get('pf_20d')):.2f} / Exp：{row.get('expectancy_grade', '-')}",
                f"現在値：{plan.get('close', '-')}",
                f"損切り：{plan.get('stop_line', '-')} / 利確：{plan.get('take_profit_line', '-')}",
                "株数："
                f"1万円={plan.get('lot_10k', '-')} / 2万円={plan.get('lot_20k', '-')} / 3万円={plan.get('lot_30k', '-')}",
            ]
        )
    if len(rows) > 3:
        lines.append(f"ほか{len(rows) - 3}件。詳細レポート参照。")
    return "\n".join(lines)


def weekday_jp(date_text: str) -> str:
    names = "月火水木金土日"
    try:
        return names[datetime.fromisoformat(date_text).date().weekday()]
    except Exception:
        return "-"


def lot_label_for_push(label: object) -> str:
    text = str(label or "-")
    text = text.replace("1株の想定損失", "1株損失").replace("円が予算超過", "円")
    text = text.replace("円", "").replace("単元未満株前提", "単元未満")
    return text


def candidate_push_lines(rows: list[dict[str, object]], monster: bool) -> list[str]:
    if not rows:
        return ["  なし"]
    lines: list[str] = []
    for row in rows[:5]:
        plan = row.get("lot_plan", {}) or {}
        lines.extend(
            [
                f"  {short_name(row)}",
                f"  ├ Grade: {row.get('aggressive_grade', row.get('trend_grade', '-'))} | PF {safe_float(row.get('pf_20d')):.2f} | +10%到達 {pct(row.get('plus10_rate'), 0)} | Exp {row.get('expectancy_grade', '-')}",
                f"  ├ 現在値 ¥{plan.get('close', '-')} | 🛑 損切 ¥{plan.get('stop_line', '-')} ({'-20%' if monster else '-15%'}) | 🎯 利確 ¥{plan.get('take_profit_line', '-')} ({'+30%' if monster else '+25%'})",
                f"  └ 💰 1万:{lot_label_for_push(plan.get('lot_10k'))} / 2万:{lot_label_for_push(plan.get('lot_20k'))} / 3万:{lot_label_for_push(plan.get('lot_30k'))}",
            ]
        )
    if len(rows) > 5:
        lines.append(f"  ほか{len(rows) - 5}件。詳細レポート参照。")
    return lines



def short_md_date(date_text: str) -> str:
    try:
        d = datetime.fromisoformat(date_text).date()
        return f"{d.month}/{d.day}"
    except Exception:
        return date_text


def slack_title(title_label: str, data_date: str) -> str:
    run_date = now_jst().date()
    try:
        data_d = datetime.fromisoformat(data_date).date()
    except Exception:
        return f"【Easy Trend】{data_date} 日本株：{title_label}"
    if run_date == data_d:
        return f"【Easy Trend】{data_d.isoformat()} 日本株：{title_label}"
    return f"【Easy Trend】{run_date.month}/{run_date.day}実行：{title_label}（データ{data_d.month}/{data_d.day}）"

def build_slack_summary(payload: dict[str, object], md_path: Path) -> str:
    date_s = str(payload.get("date", now_jst().date().isoformat()))
    counts = payload.get("counts", {}) or {}
    market = payload.get("market", {}) or {}
    regime = payload.get("market_regime", {}) or {}
    themes = payload.get("themes", {}) or {}
    tier_info = payload.get("risk_tier", {}) or {"tier": 0, "reason": "実績蓄積中 0/20件"}
    buy_candidates = payload.get("buy_candidates", []) or []
    hero_rows = payload.get("hero_watch", []) or []

    buckets = {"near_buy": [], "top_watch": [], "wait": [], "no_buy": []}
    for row in hero_rows:
        buckets[hero_mobile_bucket(row)].append(row)

    present_codes = {str(r.get("code")) for rows in buckets.values() for r in rows}
    missing_required = [code for code in MOBILE_REQUIRED_CODES if code not in present_codes]
    for code in missing_required:
        buckets["wait"].append({"code": code, "name": SHORT_NAMES.get(code, "-"), "judgement": "データなし"})

    strong_themes = themes.get("strong", []) or []
    strong_theme_text = ", ".join(str(t.get("theme")) for t in strong_themes[:3]) or "なし"
    semi_status = mobile_theme_status(themes.get("semi"))
    memory_status = mobile_theme_status(themes.get("memory"))
    monster_count = int(counts.get("monster", 0) or 0)
    watch_count = int(counts.get("aggressive_watch", 0) or 0)

    rel_md = f"output/{md_path.name}"
    run_date = now_jst().date()
    try:
        mismatch = run_date != datetime.fromisoformat(date_s).date()
    except Exception:
        mismatch = True
    warning_line = f"\n{DATA_DATE_WARNING}" if mismatch else ""
    if not jpholiday_available():
        warning_line += f"\n{JPHOLIDAY_WARNING}"
    tracking_warning = "\n⚠️ トラッキング失敗" if TRACKING_FAILURE_MARKER.exists() else ""
    forward_line = ""
    try:
        from track_easy_trend_forward import load_forward_log, slack_forward_line, tracking_summary

        forward_line = "\n" + slack_forward_line(tracking_summary(load_forward_log(FORWARD_LOG)))
    except Exception:
        forward_line = ""
    title_icon = "🟢" if buy_candidates else "⚪"
    title = f"{title_icon} Easy Trend Daily | {date_s} ({weekday_jp(date_s)})"
    demoted_rows = payload.get("demoted_by_safety", []) or []
    demoted_line = ""
    if demoted_rows:
        shown = " / ".join(f"{r.get('code')} {r.get('reason', r.get('risk_grade', '-'))}" for r in demoted_rows[:5])
        demoted_line = f"\n⬇️ 安全フィルタ降格: {len(demoted_rows)}件({shown})"
    weak_line = "\n⚠️ 市場レジーム弱含み。新規買いは特に慎重に。" if market_regime_weak(regime) else ""

    monster_rows = [r for r in buy_candidates if is_monster_row(r)]
    buy_rows = [r for r in buy_candidates if not is_monster_row(r)]
    if buy_candidates:
        text = "\n".join(
            [
                f"{title}{warning_line}{tracking_warning}",
                "━━━━━━━━━━━━━━━━━━",
                "📊 今日の判断: 買い候補あり(TV確認後に判断)",
                f"🌐 市場: {market_regime_text(regime)}{weak_line}",
                f"🔥 強テーマ: {strong_theme_text}",
                risk_tier_line(tier_info),
                "",
                f"🦖 MONSTER候補 ({len(monster_rows)})",
                "⚠️ Monster出口(-20%/+30%)は検証9件のみ。当面は通常ロット推奨。",
                *candidate_push_lines(monster_rows, monster=True),
                "",
                f"⚡ BUY候補 ({len(buy_rows)})",
                *candidate_push_lines(buy_rows, monster=False),
                f"{demoted_line}",
                "",
                f"👀 条件接近(監視) ({len(buckets['near_buy'])}): {limited_names(buckets['near_buy'], 5)}",
                "",
                FINAL_CHECKLIST,
                "",
                EXPECTANCY_CAVEAT,
                forward_line.strip(),
                f"詳細: {rel_md}",
            ]
        )
    else:
        text = "\n".join(
            [
                f"{title}{warning_line}{tracking_warning}",
                "━━━━━━━━━━━━━━━━━━",
                "📊 今日の判断: ノートレ",
                f"🌐 市場: {market_regime_text(regime)}{weak_line}",
                f"🔥 強テーマ: {strong_theme_text}",
                risk_tier_line(tier_info),
                f"👀 条件接近(監視) ({len(buckets['near_buy'])}): {limited_names(buckets['near_buy'], 5)}",
                f"○ 監視上位: {limited_names(buckets['top_watch'], 5)}",
                f"上昇 {pct(market.get('ret_up_pct'), 1)} / 下落 {pct(market.get('ret_down_pct'), 1)}",
                EXPECTANCY_CAVEAT,
                forward_line.strip(),
                f"詳細: {rel_md}",
            ]
        )
    limit = 3600 if buy_candidates else 1800
    if len(text) > limit:
        text = text[: limit - 20].rstrip() + "\n...詳細参照"
    return text

def post_slack(text: str, no_slack: bool = False) -> bool:
    if no_slack:
        logging.warning("Slack通知は--no-slack指定によりスキップしました。")
        return False
    webhook = os.environ.get("SLACK_WEBHOOK_URL", "").strip()
    if not webhook:
        logging.warning("SLACK_WEBHOOK_URL未設定のためSlack通知をスキップしました。")
        print("WARNING: SLACK_WEBHOOK_URL is not set. Slack notification skipped.")
        return False
    data = json.dumps({"text": text}, ensure_ascii=False).encode("utf-8")
    req = request.Request(webhook, data=data, headers={"Content-Type": "application/json"}, method="POST")
    context = urlopen_context()
    with request.urlopen(req, timeout=30, context=context) as resp:
        ok = 200 <= resp.status < 300
    logging.info("Slack通知%s", "成功" if ok else "失敗")
    return ok


def run_forward_tracking_best_effort(report_json: Path) -> None:
    try:
        proc = subprocess.run(
            [sys.executable, "track_easy_trend_forward.py", "--report-json", str(report_json)],
            cwd=PROJECT_DIR,
            text=True,
            capture_output=True,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError((proc.stderr or proc.stdout or "forward tracking failed").strip()[-1000:])
        if TRACKING_FAILURE_MARKER.exists():
            TRACKING_FAILURE_MARKER.unlink()
        if proc.stdout:
            logging.info("forward tracking: %s", proc.stdout.strip())
    except Exception as exc:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        TRACKING_FAILURE_MARKER.write_text(f"{now_jst().isoformat()} {type(exc).__name__}: {exc}\n", encoding="utf-8")
        logging.error("forward tracking failed: %s", exc)


def save_report(latest: pd.Timestamp, report: str, payload: dict[str, object]) -> tuple[Path, Path]:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    date_s = latest.date().isoformat()
    md = OUT_DIR / f"daily_slack_report_{date_s}.md"
    js = OUT_DIR / f"daily_slack_report_{date_s}.json"
    md.write_text(report + "\n", encoding="utf-8")
    js.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    logging.info("レポート保存: %s %s", md, js)
    return md, js


def error_report(step: str, exc: BaseException) -> str:
    detail = str(exc).splitlines()[0][:160]
    jpholiday_note = f"{JPHOLIDAY_WARNING}\n" if not jpholiday_available() else ""
    return f"""🚨【Easy Trend ERROR / データ異常】{now_jst().date().isoformat()}
これは通常のノートレ通知ではありません。本日の新規買い判断は行わないでください。
{jpholiday_note}ステップ：{step}
内容：{type(exc).__name__}: {detail}
対応：既存データ保護。手動確認してください。
ログ：logs/easy_trend_daily.log
"""


def main() -> int:
    args = parse_args()
    setup_logging()
    load_dotenv()
    logging.info("Easy Trend daily start")
    step = "初期化"
    try:
        step = "Bot日次生成"
        run_steps(args.skip_run)
        step = "データ鮮度チェック"
        status = latest_data_status()
        if status["is_stale"] or not status["rows_ok"]:
            raise RuntimeError(str(status["update_note"]))
        step = "出力読み込み"
        latest = status["latest"]
        outputs = read_outputs(latest)
        step = "Slack日次レポート作成"
        merged = merge_frames(outputs["evaluation"], outputs["aggressive"], outputs["expectancy"])
        report, payload = make_report(merged, latest, status, outputs["paths"], outputs["theme_md"])
        md_path, json_path = save_report(latest, report, payload)
        save_risk_tier_state(payload.get("risk_tier", {}) or {"tier": 0})
        slack_text = build_slack_summary(payload, md_path)
        step = "Slack通知"
        post_slack(slack_text, args.no_slack)
        step = "フォワードトラッキング"
        run_forward_tracking_best_effort(json_path)
        logging.info("Easy Trend daily done")
        return 0
    except Exception as exc:
        logging.error("daily run failed at %s: %s", step, exc)
        logging.error(traceback.format_exc())
        text = error_report(step, exc)
        try:
            post_slack(text, args.no_slack)
        except Exception as slack_exc:
            logging.error("Slackエラー通知も失敗: %s", slack_exc)
        print(text)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
