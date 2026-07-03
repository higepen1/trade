from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pandas as pd

from search_a_prime_filters_longterm import max_consecutive_losses, max_drawdown_pct, profit_factor
from validate_trend_score_top500 import danger_flags, load_daily, md_table


TOP2000_DAILY = Path("data/processed/top2000_daily/top2000_daily.csv")
TOP2000_UNIVERSE = Path("data/top2000_universe.csv")
TOP500_DAILY = Path("data/jp_stocks_daily_yfinance_top500_longterm.csv")
EXTRA_DAILY = Path("data/jp_stocks_daily_yfinance.csv")
SOCIAL_HEAT = Path("data/manual/social_heat.csv")
PAPER_LOG = Path("data/paper_trade_log.csv")
OUT_DIR = Path("output")

THEME_KEYWORDS = {
    "AI": ["AI", "データ", "ソフトバンク", "SHIFT", "さくら", "カバー", "データセクション"],
    "半導体": ["半導体", "アドバンテスト", "レーザーテック", "東京エレクトロン", "ディスコ", "SCREEN", "ルネサス", "ソシオ", "キオクシア"],
    "半導体製造装置": ["アドバンテスト", "東京エレクトロン", "ディスコ", "SCREEN", "TOWA", "ローツェ"],
    "半導体材料": ["SUMCO", "イビデン", "トリケミカル", "JX金属", "メック", "レゾナック"],
    "メモリ": ["キオクシア", "メモリ"],
    "データセンター": ["データセンター", "フジクラ", "古河電気工業", "SWCC", "住友電気"],
    "電線": ["フジクラ", "古河電気工業", "住友電気", "SWCC", "電線"],
    "電力インフラ": ["電力", "電源開発", "東京電力", "北海道電力", "関西電力", "中部電力"],
    "銅": ["JX金属", "三井金属", "住友金属鉱山", "銅"],
    "蓄電池": ["GSユアサ", "パナソニック", "蓄電池", "電池"],
    "ロボット": ["ファナック", "安川電機", "ロボット", "SMC", "THK"],
    "FA": ["ファナック", "安川電機", "SMC", "キーエンス", "CKD"],
    "防衛": ["IHI", "三菱重工", "川崎重工", "石川製作所", "防衛"],
    "宇宙": ["宇宙", "アストロスケール", "ispace", "IHI"],
    "量子": ["量子", "QDレーザ"],
    "光通信": ["QDレーザ", "フジクラ", "古河電気工業", "光通信"],
    "生成AI関連": ["AI", "生成AI", "半導体", "データセンター"],
    "水素": ["水素", "岩谷", "川崎重工"],
    "原子力": ["原子力", "助川電気", "三菱重工"],
}

CASE_CODES = ["285A", "6857", "6920", "5803", "5801", "5016", "6954", "6506", "6613"]


def sha_lines(path: Path = PAPER_LOG) -> tuple[str, int]:
    h = hashlib.sha256()
    lines = 0
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
            lines += chunk.count(b"\n")
    return h.hexdigest(), lines


def ensure_social_heat_template() -> None:
    SOCIAL_HEAT.parent.mkdir(parents=True, exist_ok=True)
    if not SOCIAL_HEAT.exists():
        SOCIAL_HEAT.write_text("date,code,yahoo_posts,x_mentions,news_count,social_heat_score\n", encoding="utf-8")


def data_source_label() -> str:
    if TOP2000_DAILY.exists():
        return "top2000"
    return "fallback_top500_plus_available_extra"


def combined_fallback_daily() -> Path:
    top = pd.read_csv(TOP500_DAILY, dtype={"code": str}, parse_dates=["date"], low_memory=False)
    frames = [top]
    if EXTRA_DAILY.exists():
        extra = pd.read_csv(EXTRA_DAILY, dtype={"code": str}, parse_dates=["date"], low_memory=False)
        extra = extra[~extra["code"].isin(set(top["code"].unique()))].copy()
        if not extra.empty:
            frames.append(extra)
    tmp = OUT_DIR / "_tmp_momentum_fallback_daily.csv"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    pd.concat(frames, ignore_index=True).drop_duplicates(["date", "code"], keep="last").to_csv(tmp, index=False)
    return tmp


def load_source_daily(start: str = "2021-04-07") -> tuple[dict[str, pd.DataFrame], str, Path]:
    ensure_social_heat_template()
    if TOP2000_DAILY.exists():
        return load_daily(TOP2000_DAILY, start), "top2000", TOP2000_DAILY
    tmp = combined_fallback_daily()
    try:
        return load_daily(tmp, start), "fallback_top500_plus_available_extra", tmp
    finally:
        tmp.unlink(missing_ok=True)


def safe(v: object) -> float:
    if v is None:
        return 0.0
    if isinstance(v, str) and v == "":
        return 0.0
    if pd.isna(v):
        return 0.0
    return float(v)


def add_momentum_features(daily: dict[str, pd.DataFrame]) -> None:
    for code, g in list(daily.items()):
        x = g.copy()
        close = x["close"].astype(float)
        high = x["high"].astype(float)
        low = x["low"].astype(float)
        value = x["value"].astype(float)
        x["ret1_pct"] = close.pct_change() * 100
        x["ret40_pct"] = close.pct_change(40) * 100
        x["body_pct"] = (x["close"] / x["open"] - 1) * 100
        x["high_all_prev"] = high.shift(1).cummax()
        x["break_all_time"] = close > x["high_all_prev"]
        x["low20_prev"] = low.shift(1).rolling(20).min()
        x["low60_prev"] = low.shift(1).rolling(60).min()
        x["rise_from_low20_pct"] = (close / x["low20_prev"] - 1) * 100
        x["rise_from_low60_pct"] = (close / x["low60_prev"] - 1) * 100
        x["recent_high10"] = high.shift(1).rolling(10).max()
        x["pullback_from_recent_high_pct"] = (close / x["recent_high10"] - 1) * 100
        x["dist_ma25_pct"] = (close / x["ma25"] - 1) * 100
        x["dist_ma75_pct"] = (close / x["ma75"] - 1) * 100
        x["above_ma25"] = close > x["ma25"]
        x["above_ma75"] = close > x["ma75"]
        x["ma75_up"] = x["ma75"] > x["ma75"].shift(10)
        x["hold_ma25"] = low >= x["ma25"] * 0.98
        x["ma25_reclaim"] = (close > x["ma25"]) & (close.shift(1) <= x["ma25"].shift(1))
        x["vol5_avg"] = x["volume"].rolling(5).mean()
        x["value5_avg"] = value.rolling(5).mean()
        x["volume5_ratio"] = x["vol5_avg"] / x["vol_avg20"]
        x["value5_ratio"] = x["value5_avg"] / x["value_avg20"]
        x["value_avg60"] = value.shift(1).rolling(60).mean()
        x["value_surge"] = x["value_ratio"] >= 2
        x["value_high_5d"] = (value > x["value_avg20"] * 1.5).rolling(5).sum()
        x["value_avg20_slope"] = x["value_avg20"] / x["value_avg20"].shift(20)
        x["price_holds_after_volume"] = (x["value_high_5d"] >= 3) & (close >= x["ma25"])
        x["open_to_close_pct"] = (x["close"] / x["open"] - 1) * 100
        x["high_to_close_drop_pct"] = (x["close"] / x["high"] - 1) * 100
        x["long_lower_shadow"] = ((x[["open", "close"]].min(axis=1) - low) / close * 100) >= 4
        x["bearish"] = close < x["open"]
        x["gap_up"] = x["open"] > x["prev_close"] * 1.03
        x["ret20_plus50"] = x["ret20_pct"] >= 50
        x["stop_high_like"] = x["ret1_pct"] >= 18
        x["stop_high_streak"] = x["stop_high_like"].rolling(3).sum()
        x["next_gap_pct"] = (x["open"].shift(-1) / close - 1) * 100
        for days in [20, 40, 60]:
            fut_high = pd.concat([high.shift(-i) for i in range(1, days + 1)], axis=1).max(axis=1)
            fut_low = pd.concat([low.shift(-i) for i in range(1, days + 1)], axis=1).min(axis=1)
            x[f"max_gain_{days}d_pct"] = (fut_high / close - 1) * 100
            x[f"max_loss_{days}d_pct"] = (fut_low / close - 1) * 100
        bad_cols = [x["bad_price_adjustment"].astype(bool).shift(-i, fill_value=False) for i in range(0, 61)]
        x["split_flag"] = pd.concat(bad_cols, axis=1).max(axis=1).astype(bool) | (x["max_gain_60d_pct"] > 1000)
        daily[code] = x


def theme_tags(code: str, name: str) -> list[str]:
    explicit = {
        "285A": ["半導体", "メモリ", "生成AI関連"],
        "6857": ["半導体", "半導体製造装置", "生成AI関連"],
        "6920": ["半導体", "半導体製造装置"],
        "5803": ["電線", "データセンター", "光通信"],
        "5801": ["電線", "データセンター", "光通信"],
        "5016": ["半導体材料", "銅"],
        "6954": ["ロボット", "FA"],
        "6506": ["ロボット", "FA"],
        "6613": ["量子", "光通信"],
    }
    if code in explicit:
        return explicit[code]
    tags = []
    text = f"{code} {name}"
    for tag, words in THEME_KEYWORDS.items():
        if any(w.lower() in text.lower() for w in words):
            tags.append(tag)
    return sorted(set(tags)) or ["その他テーマ"]


def business_reality_note(code: str, name: str, tags: list[str]) -> str:
    if code in {"285A", "6857", "6920", "5803", "5801", "5016", "6954", "6506", "6613"}:
        return "テーマ本命候補。工場/設備/研究開発など事業実態の追加調査対象。"
    if any(t in tags for t in ["半導体", "電線", "電力インフラ", "ロボット", "データセンター"]):
        return "テーマ関連。事業実態は有価証券報告書/会社資料で補完推奨。"
    return "テーマ補助情報なし。手動メモで補完。"


def social_heat_map() -> pd.DataFrame:
    ensure_social_heat_template()
    return pd.read_csv(SOCIAL_HEAT, dtype={"code": str})


def social_score(social: pd.DataFrame, date: pd.Timestamp, code: str) -> float:
    if social.empty:
        return 0.0
    x = social[(pd.to_datetime(social["date"]).dt.normalize() == pd.Timestamp(date).normalize()) & (social["code"].astype(str) == str(code))]
    if x.empty or "social_heat_score" not in x:
        return 0.0
    return safe(x.iloc[-1]["social_heat_score"])


def chimpanzee_score(row: pd.Series, tags: list[str], social_heat: float) -> tuple[int, list[str]]:
    reasons = []
    price = 0
    for col, pts, label in [
        ("break20", 6, "20日高値"),
        ("break60", 6, "60日高値"),
        ("above_ma25", 4, "25日線上"),
        ("above_ma75", 4, "75日線上"),
        ("ma25_up", 5, "25日線上向き"),
    ]:
        if bool(row.get(col, False)):
            price += pts
            reasons.append(label)
    flow = 0
    vr = safe(row.get("value_ratio"))
    volr = safe(row.get("volume_ratio"))
    flow += 10 if vr >= 3 else 7 if vr >= 2 else 4 if vr >= 1.5 else 0
    flow += 8 if volr >= 3 else 5 if volr >= 2 else 3 if volr >= 1.5 else 0
    flow += 4 if safe(row.get("value_avg20")) >= 1_000_000_000 else 2 if safe(row.get("value_avg20")) >= 100_000_000 else 0
    flow += 3 if safe(row.get("value_high_5d")) >= 3 else 0
    rel = 0
    rel20 = safe(row.get("rel20_pct"))
    rel60 = safe(row.get("rel60_pct"))
    rel += 10 if rel20 >= 20 else 7 if rel20 >= 10 else 4 if rel20 >= 5 else 0
    rel += 7 if rel60 >= 20 else 4 if rel60 >= 10 else 2 if rel60 >= 5 else 0
    theme = 0
    if any(t in tags for t in ["AI", "半導体", "半導体製造装置", "半導体材料", "メモリ", "データセンター", "電線", "電力インフラ", "銅", "蓄電池", "ロボット", "FA", "防衛", "宇宙", "量子", "光通信", "生成AI関連", "水素", "原子力"]):
        theme += 10
    if any(t in tags for t in ["半導体製造装置", "半導体材料", "電線", "ロボット", "FA", "電力インフラ"]):
        theme += 5
    social_pts = min(10, int(social_heat))
    risk = 0
    risk_items = [
        ("danger_today_plus10", 4),
        ("danger_5d_plus25", 5),
        ("danger_long_upper", 5),
        ("danger_low_close", 4),
        ("danger_gap_bear", 4),
        ("split_flag", 10),
        ("danger_low_value", 8),
        ("danger_hundred_loss_over20k", 3),
    ]
    for col, pts in risk_items:
        if bool(row.get(col, False)):
            risk += pts
    if safe(row.get("next_gap_pct")) >= 10:
        risk += 4
    score = max(0, min(100, price + flow + rel + theme + social_pts - min(30, risk)))
    return int(score), reasons


def big_winner_cases(daily: dict[str, pd.DataFrame]) -> pd.DataFrame:
    rows = []
    social = social_heat_map()
    for code, g in daily.items():
        last_i = -1000
        tags = theme_tags(code, str(g["name"].dropna().iloc[-1]) if "name" in g else code)
        for i, row in g.iterrows():
            if i < 80 or i + 60 >= len(g) or bool(row.get("split_flag", False)):
                continue
            hit = row["max_gain_20d_pct"] >= 20 or row["max_gain_40d_pct"] >= 30 or row["max_gain_60d_pct"] >= 50 or row["max_gain_60d_pct"] >= 100
            if not hit or int(i) - last_i < 20:
                continue
            flags = danger_flags(row)
            sc, _ = chimpanzee_score(row, tags, social_score(social, row["date"], code))
            rows.append(
                {
                    "code": code,
                    "name": row["name"],
                    "signal_date": row["date"],
                    "theme_tags": ";".join(tags),
                    "chimpanzee_score": sc,
                    "close": safe(row["close"]),
                    "max_gain_20d_pct": safe(row["max_gain_20d_pct"]),
                    "max_gain_40d_pct": safe(row["max_gain_40d_pct"]),
                    "max_gain_60d_pct": safe(row["max_gain_60d_pct"]),
                    "max_loss_60d_pct": safe(row["max_loss_60d_pct"]),
                    "value_ratio": safe(row["value_ratio"]),
                    "volume_ratio": safe(row["volume_ratio"]),
                    "value_avg20": safe(row["value_avg20"]),
                    "break20": bool(row["break20"]),
                    "break60": bool(row["break60"]),
                    "break_ytd": bool(row["break_ytd"]),
                    "break_all_time": bool(row["break_all_time"]),
                    "ret1_pct": safe(row["ret1_pct"]),
                    "ret5_pct": safe(row["ret5_pct"]),
                    "ret10_pct": safe(row["ret10_pct"]),
                    "ret20_pct": safe(row["ret20_pct"]),
                    "ret40_pct": safe(row["ret40_pct"]),
                    "ret60_pct": safe(row["ret60_pct"]),
                    "rel20_pct": safe(row["rel20_pct"]),
                    "rel60_pct": safe(row["rel60_pct"]),
                    "dist_ma25_pct": safe(row["dist_ma25_pct"]),
                    "close_position": safe(row["close_position"]),
                    "long_upper": bool(row["danger_long_upper"]),
                    "danger_flags": ";".join(flags),
                    "danger_flags_count": len(flags),
                    "tradable_50m": bool(safe(row["value_avg20"]) >= 50_000_000 and safe(row["close"]) >= 300 and len(flags) < 3),
                    "tradable_100m": bool(safe(row["value_avg20"]) >= 100_000_000 and safe(row["close"]) >= 300 and len(flags) < 3),
                    "business_note": business_reality_note(code, str(row["name"]), tags),
                }
            )
            last_i = int(i)
    return pd.DataFrame(rows)


def pattern_masks(g: pd.DataFrame, tags: list[str]) -> dict[str, pd.Series]:
    theme_core = any(t in tags for t in ["AI", "半導体", "電線", "電力インフラ", "ロボット", "蓄電池", "データセンター", "半導体製造装置", "半導体材料"])
    recent_value_surge = (g["value_ratio"] >= 2).shift(1).rolling(10).max().fillna(False).astype(bool)
    recent_big = ((g["ret1_pct"] >= 10) & (g["bullish"])).shift(1).rolling(20).max().fillna(False).astype(bool)
    return {
        "Pattern A:モメンタム初動ブレイク": ((g["break20"] | g["break60"]) & (g["value_ratio"] >= 2) & (g["volume_ratio"] >= 1.5) & (g["rel20_pct"] >= 5) & (g["ret1_pct"] < 15) & (g["ret5_pct"] < 40) & ~g["danger_long_upper"] & (g["close_position"] >= 0.7) & (g["value_avg20"] >= 100_000_000)).fillna(False),
        "Pattern B:材料急騰後の初押し": (recent_big & g["pullback_from_recent_high_pct"].between(-15, -5) & g["hold_ma25"] & g["volume_contract"] & (g["value_avg20_slope"] >= 1) & g["bullish"] & (g["rel20_pct"] > 0)).fillna(False),
        "Pattern C:出来高急増からの継続": (recent_value_surge & (g["pullback_from_recent_high_pct"] >= -12) & g["hold_ma25"] & (g["value_avg20_slope"] > 1.2) & g["break20"] & (g["rel20_pct"] >= 10)).fillna(False),
        "Pattern D:テーマ本命大型モメンタム": (theme_core & (g["value_avg20"] >= 1_000_000_000) & (g["break20"] | g["break60"]) & (g["rel20_pct"] >= 10) & g["above_ma25"] & g["above_ma75"] & (g["ret5_pct"] < 25) & ~g["danger_long_upper"]).fillna(False),
        "Pattern E:危険なモメンタムチンパンジー": ((g["ret1_pct"] >= 15) | (g["ret5_pct"] >= 40) | g["danger_long_upper"] | g["danger_low_close"] | g["danger_gap_bear"] | (g["value_avg20"] < 50_000_000) | g["split_flag"] | (g["next_gap_pct"] >= 10)).fillna(False),
    }


def pattern_signals(daily: dict[str, pd.DataFrame]) -> pd.DataFrame:
    rows = []
    social = social_heat_map()
    for code, g in daily.items():
        tags = theme_tags(code, str(g["name"].dropna().iloc[-1]))
        masks = pattern_masks(g, tags)
        for pattern, mask in masks.items():
            last_i = -1000
            for i in g.index[mask]:
                if i < 80 or i + 61 >= len(g) or int(i) - last_i < 10 or bool(g.loc[i : i + 60, "split_flag"].any()):
                    continue
                row = g.loc[i]
                flags = danger_flags(row)
                score, reasons = chimpanzee_score(row, tags, social_score(social, row["date"], code))
                rows.append(
                    {
                        "code": code,
                        "name": row["name"],
                        "signal_date": row["date"],
                        "buy_date": g.loc[i + 1, "date"],
                        "buy_price": safe(g.loc[i + 1, "open"]),
                        "pattern": pattern,
                        "chimpanzee_score": score,
                        "score_reasons": ";".join(reasons),
                        "theme_tags": ";".join(tags),
                        "value_avg20": safe(row["value_avg20"]),
                        "value_ratio": safe(row["value_ratio"]),
                        "volume_ratio": safe(row["volume_ratio"]),
                        "rel20_pct": safe(row["rel20_pct"]),
                        "rel60_pct": safe(row["rel60_pct"]),
                        "ret1_pct": safe(row["ret1_pct"]),
                        "ret5_pct": safe(row["ret5_pct"]),
                        "danger_flags": ";".join(flags),
                        "danger_flags_count": len(flags),
                        "tradable": bool(safe(row["value_avg20"]) >= 50_000_000 and safe(row["close"]) >= 300 and len(flags) < 3 and not pattern.startswith("Pattern E")),
                    }
                )
                last_i = int(i)
    out = pd.DataFrame(rows)
    if not out.empty:
        out = out.sort_values(["buy_date", "chimpanzee_score", "value_ratio", "rel20_pct"], ascending=[True, False, False, False]).reset_index(drop=True)
    return out


EXIT_RULES = {
    "Exit A:+20/-8/40": "tp20_stop8_40",
    "Exit B:+30/-10/60": "tp30_stop10_60",
    "Exit C:+10後建値/30": "be10_30",
    "Exit D:25日線割れ/40": "ma25_40",
    "Exit E:高値-10%トレール/60": "trail10_60",
}


def evaluate_exit(g: pd.DataFrame, buy_date: pd.Timestamp, buy_price: float, mode: str) -> dict[str, object] | None:
    idx = g.index[g["date"].dt.normalize().eq(pd.Timestamp(buy_date).normalize())]
    if not len(idx):
        return None
    start = int(idx[0])
    max_days = 60 if mode in {"tp30_stop10_60", "trail10_60"} else 40 if mode in {"tp20_stop8_40", "ma25_40"} else 30
    future = g.iloc[start : start + max_days].copy()
    if len(future) < 5 or bool(future["split_flag"].any()):
        return None
    stop = buy_price * (0.90 if mode == "tp30_stop10_60" else 0.92)
    dyn_stop = stop
    peak = buy_price
    hit10 = hit20 = hit30 = hit50 = hit100 = hit8 = False
    for day, row in enumerate(future.itertuples(index=False), start=1):
        high = safe(row.high)
        low = safe(row.low)
        close = safe(row.close)
        peak = max(peak, high)
        hit10 = hit10 or high >= buy_price * 1.10
        hit20 = hit20 or high >= buy_price * 1.20
        hit30 = hit30 or high >= buy_price * 1.30
        hit50 = hit50 or high >= buy_price * 1.50
        hit100 = hit100 or high >= buy_price * 2.00
        hit8 = hit8 or low <= buy_price * 0.92
        if mode == "be10_30" and peak >= buy_price * 1.10:
            dyn_stop = max(dyn_stop, buy_price)
        if mode == "trail10_60":
            dyn_stop = max(dyn_stop, peak * 0.90)
        if low <= dyn_stop:
            return exit_result(future.iloc[:day], buy_price, dyn_stop, day, "stop/trail", hit10, hit20, hit30, hit50, hit100, hit8)
        if mode == "tp20_stop8_40" and high >= buy_price * 1.20:
            return exit_result(future.iloc[:day], buy_price, buy_price * 1.20, day, "take_profit", hit10, True, hit30, hit50, hit100, hit8)
        if mode == "tp30_stop10_60" and high >= buy_price * 1.30:
            return exit_result(future.iloc[:day], buy_price, buy_price * 1.30, day, "take_profit", hit10, hit20, True, hit50, hit100, hit8)
        if mode == "ma25_40" and pd.notna(row.ma25) and close < safe(row.ma25):
            return exit_result(future.iloc[:day], buy_price, close, day, "ma25_break", hit10, hit20, hit30, hit50, hit100, hit8)
    last = safe(future.iloc[-1]["close"])
    return exit_result(future, buy_price, last, len(future), "timeout", hit10, hit20, hit30, hit50, hit100, hit8)


def exit_result(future: pd.DataFrame, buy: float, exit_price: float, days: int, reason: str, hit10: bool, hit20: bool, hit30: bool, hit50: bool, hit100: bool, hit8: bool) -> dict[str, object]:
    return {
        "return_pct": round((exit_price / buy - 1) * 100, 4),
        "holding_days": days,
        "exit_reason": reason,
        "max_gain_pct": round((safe(future["high"].max()) / buy - 1) * 100, 4),
        "max_loss_pct": round((safe(future["low"].min()) / buy - 1) * 100, 4),
        "hit_plus_10": hit10,
        "hit_plus_20": hit20,
        "hit_plus_30": hit30,
        "hit_plus_50": hit50,
        "hit_plus_100": hit100,
        "hit_minus_8": hit8,
    }


def backtest(signals: pd.DataFrame, daily: dict[str, pd.DataFrame]) -> pd.DataFrame:
    rows = []
    if signals.empty:
        return pd.DataFrame()
    for exit_name, mode in EXIT_RULES.items():
        for _, sig in signals.iterrows():
            if str(sig["pattern"]).startswith("Pattern E") or not bool(sig["tradable"]):
                continue
            res = evaluate_exit(daily[str(sig["code"])], pd.Timestamp(sig["buy_date"]), safe(sig["buy_price"]), mode)
            if res:
                rows.append({**sig.to_dict(), "exit_rule": exit_name, **res})
    return pd.DataFrame(rows)


def stats(df: pd.DataFrame) -> dict[str, object]:
    if df.empty:
        return {}
    r = df["return_pct"].astype(float)
    returns = r.tolist()
    yearly = {}
    for y, g in df.groupby(pd.to_datetime(df["buy_date"]).dt.year):
        rs = g["return_pct"].astype(float).tolist()
        yearly[str(int(y))] = {"count": len(rs), "avg": round(float(pd.Series(rs).mean()), 2), "pf": round(profit_factor(rs), 2) if profit_factor(rs) else ""}
    contrib = df.groupby(["code", "name"])["return_pct"].sum().sort_values(ascending=False).head(10).reset_index().to_dict("records")
    return {
        "count": len(df),
        "avg_return_pct": round(float(r.mean()), 2),
        "median_return_pct": round(float(r.median()), 2),
        "win_rate_pct": round(float((r > 0).mean() * 100), 2),
        "pf": round(profit_factor(returns), 2) if profit_factor(returns) else "",
        "max_dd_pct": round(max_drawdown_pct(returns), 2),
        "max_profit_pct": round(float(r.max()), 2),
        "max_loss_pct": round(float(r.min()), 2),
        "hit10_rate_pct": round(float(df["hit_plus_10"].mean() * 100), 2),
        "hit20_rate_pct": round(float(df["hit_plus_20"].mean() * 100), 2),
        "hit30_rate_pct": round(float(df["hit_plus_30"].mean() * 100), 2),
        "hit50_rate_pct": round(float(df["hit_plus_50"].mean() * 100), 2),
        "hit100_rate_pct": round(float(df["hit_plus_100"].mean() * 100), 2),
        "hit_minus8_rate_pct": round(float(df["hit_minus_8"].mean() * 100), 2),
        "avg_max_gain_pct": round(float(df["max_gain_pct"].mean()), 2),
        "avg_max_loss_pct": round(float(df["max_loss_pct"].mean()), 2),
        "avg_holding_days": round(float(df["holding_days"].mean()), 2),
        "yearly": json.dumps(yearly, ensure_ascii=False),
        "top_contributors": json.dumps(contrib, ensure_ascii=False),
    }


def grouped_stats(trades: pd.DataFrame) -> pd.DataFrame:
    rows = []
    if trades.empty:
        return pd.DataFrame()
    for keys, g in trades.groupby(["pattern", "exit_rule"]):
        rows.append({"pattern": keys[0], "exit_rule": keys[1], **stats(g)})
    return pd.DataFrame(rows)


def position_sizing(trades: pd.DataFrame) -> pd.DataFrame:
    if trades.empty:
        return pd.DataFrame()
    candidates = trades.sort_values(["buy_date", "chimpanzee_score", "value_ratio", "rel20_pct"], ascending=[True, False, False, False])
    rows = []
    for scheme in ["最大損失5,000円方式", "最大損失1万円方式", "最大損失2万円方式", "10万円固定", "20万円固定", "100株固定"]:
        for max_pos in [1, 2]:
            rows.append(simulate_equity(candidates, scheme, max_pos))
    return pd.DataFrame(rows)


def shares_for(buy: float, scheme: str, equity: float) -> int:
    if scheme == "最大損失5,000円方式":
        return int(5_000 // (buy * 0.08))
    if scheme == "最大損失1万円方式":
        return int(10_000 // (buy * 0.08))
    if scheme == "最大損失2万円方式":
        return int(20_000 // (buy * 0.08))
    if scheme == "10万円固定":
        return int(100_000 // buy)
    if scheme == "20万円固定":
        return int(200_000 // buy)
    return 100


def simulate_equity(df: pd.DataFrame, scheme: str, max_pos: int) -> dict[str, object]:
    equity = 1_000_000.0
    peak = equity
    positions = []
    pnls = []
    year_pnl = {}
    for day, g in df.groupby("buy_date", sort=True):
        day = pd.Timestamp(day)
        closing = [p for p in positions if pd.Timestamp(p["exit_date"]) <= day]
        for p in closing:
            pnl = p["shares"] * p["buy_price"] * p["return_pct"] / 100
            equity += pnl
            pnls.append(pnl)
            y = pd.Timestamp(p["exit_date"]).year
            year_pnl[y] = year_pnl.get(y, 0) + pnl
        positions = [p for p in positions if p not in closing]
        if len(positions) >= max_pos:
            continue
        cand = g.sort_values(["chimpanzee_score", "value_ratio", "rel20_pct"], ascending=[False, False, False]).iloc[0]
        sh = shares_for(safe(cand["buy_price"]), scheme, equity)
        sh = min(sh, int(equity // safe(cand["buy_price"])))
        if sh <= 0:
            continue
        positions.append({"shares": sh, "buy_price": safe(cand["buy_price"]), "return_pct": safe(cand["return_pct"]), "exit_date": day + pd.tseries.offsets.BDay(int(cand["holding_days"])), "code": cand["code"], "name": cand["name"]})
    for p in positions:
        pnl = p["shares"] * p["buy_price"] * p["return_pct"] / 100
        equity += pnl
        pnls.append(pnl)
    eq = 1_000_000.0
    max_dd = 0.0
    peak = eq
    for pnl in pnls:
        eq += pnl
        peak = max(peak, eq)
        max_dd = min(max_dd, (eq / peak - 1) * 100)
    return {
        "scheme": scheme,
        "max_positions": max_pos,
        "final_asset": round(equity, 2),
        "total_return_pct": round((equity / 1_000_000 - 1) * 100, 2),
        "max_dd_pct": round(max_dd, 2),
        "max_loss_yen": round(min(pnls), 2) if pnls else "",
        "max_consecutive_losses": max_consecutive_losses(pnls),
        "trades": len(pnls),
        "yearly_pnl": json.dumps({str(k): round(v, 2) for k, v in sorted(year_pnl.items())}, ensure_ascii=False),
        "max_profit_trade": round(max(pnls), 2) if pnls else "",
    }


def table_rows(df: pd.DataFrame, cols: list[str], limit: int = 40) -> list[list[object]]:
    if df.empty:
        return []
    return [[getattr(r, c) for c in cols] for r in df.head(limit).itertuples(index=False)]
