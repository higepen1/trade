#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import math
from dataclasses import dataclass
from pathlib import Path
from urllib.request import urlopen

import pandas as pd

from build_top500_universe import JPX_LISTED_ISSUES_URL
from research_ab_candidates import add_indicators, classify


DEFAULT_INPUT = Path("data/jp_stocks_daily_yfinance_top500_longterm.csv")
DEFAULT_TOP500 = Path("data/jp_stocks_top500_longterm.csv")
DEFAULT_ERRORS = Path("data/jp_stocks_daily_yfinance_top500_longterm_errors.csv")
DEFAULT_VALIDATION_MD = Path("output/a_prime_next_day_validation_longterm.md")
DEFAULT_VALIDATION_CSV = Path("output/a_prime_next_day_validation_longterm.csv")
DEFAULT_SIM_MD = Path("output/a_prime_position_sizing_simulation.md")
DEFAULT_SIM_CSV = Path("output/a_prime_position_sizing_simulation.csv")
DEFAULT_SHORT_VALIDATION = Path("output/a_prime_next_day_validation.csv")


@dataclass
class TradeResult:
    signal_date: str
    buy_date: str
    code: str
    name: str
    industry: str
    signal_close: float
    buy_price: float
    entry_price: float
    stop_price: float
    target_price: float
    risk_pct: float
    upside_pct: float
    e_days_elapsed: int
    score: int
    weekly_ok: str
    middle_recovery_ok: str
    large_bearish_recent: bool
    next_day_qualified: bool
    failed_reason: str
    exit_date: str
    exit_reason: str
    exit_price: float | str
    exit_return_pct: float | str
    ret_20d_close_pct: float | str
    max_gain_pct: float | str
    max_loss_pct: float | str
    hit_plus_10: bool
    hit_minus_8_or_stop: bool
    first_event: str
    holding_days: int | str
    confirmed_20d: bool


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="A'翌日維持確認ルールを長期日足データで検証します。")
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--top500", type=Path, default=DEFAULT_TOP500)
    parser.add_argument("--errors", type=Path, default=DEFAULT_ERRORS)
    parser.add_argument("--validation-report", type=Path, default=DEFAULT_VALIDATION_MD)
    parser.add_argument("--validation-csv", type=Path, default=DEFAULT_VALIDATION_CSV)
    parser.add_argument("--simulation-report", type=Path, default=DEFAULT_SIM_MD)
    parser.add_argument("--simulation-csv", type=Path, default=DEFAULT_SIM_CSV)
    parser.add_argument("--short-validation", type=Path, default=DEFAULT_SHORT_VALIDATION)
    parser.add_argument("--max-holding-days", type=int, default=20)
    return parser.parse_args()


def f2(value: float | str | None) -> float | str:
    if value is None or value == "" or (isinstance(value, float) and math.isnan(value)):
        return ""
    return round(float(value), 2)


def pct(current: float, base: float) -> float:
    return (current / base - 1) * 100


def normalize_code(value: object) -> str:
    code = str(value).strip().upper()
    if code.endswith(".0"):
        code = code[:-2]
    return code


def load_industry_map() -> dict[str, str]:
    try:
        with urlopen(JPX_LISTED_ISSUES_URL, timeout=30) as response:
            payload = response.read()
        tmp = Path("/tmp/jpx_list_for_industry.xls")
        tmp.write_bytes(payload)
        raw = pd.read_excel(tmp)
    except Exception:
        return {}

    code_col = next((col for col in raw.columns if "コード" in str(col)), None)
    if code_col is None:
        return {}
    industry_col = next((col for col in raw.columns if "33" in str(col) and "業種" in str(col) and "コード" not in str(col)), None)
    if industry_col is None:
        industry_col = next((col for col in raw.columns if "33" in str(col) and "業種" in str(col)), None)
    if industry_col is None:
        industry_col = next((col for col in raw.columns if "業種" in str(col) and "コード" not in str(col)), None)
    if industry_col is None:
        return {}
    return {
        normalize_code(row[code_col]): str(row[industry_col]).strip()
        for _, row in raw[[code_col, industry_col]].dropna().iterrows()
    }


def state_rows_for_code(raw: pd.DataFrame, industry: str) -> list[dict[str, object]]:
    g = add_indicators(raw).reset_index(drop=True)
    rows: list[dict[str, object]] = []
    setup_active = False
    setup_high = setup_low = None
    setup_index = None
    position_active = False
    entry_price = stop_price = target_price = None
    entry_index = None
    previous_buy_candidate = False

    for i, row in g.iterrows():
        if i < 80:
            previous_buy_candidate = bool(row["score"] >= 3) if not pd.isna(row["score"]) else False
            continue

        buy_candidate = bool(row["score"] >= 3)
        candidate_trigger = buy_candidate and not previous_buy_candidate
        previous_buy_candidate = buy_candidate

        if setup_active and setup_index is not None and i - setup_index > 20:
            setup_active = False
            setup_high = setup_low = None
            setup_index = None

        if candidate_trigger and not setup_active and not position_active:
            setup_active = True
            setup_high = float(row["high"])
            setup_low = float(row["low"])
            setup_index = i

        entry_signal = bool(setup_active and setup_index is not None and i > setup_index and float(row["close"]) > float(setup_high))
        if entry_signal:
            entry_price = float(row["close"])
            stop_price = min(float(setup_low), entry_price - float(row["atr"]) * 2)
            target_price = entry_price * 1.10
            entry_index = i
            position_active = True
            setup_active = False
            setup_high = setup_low = None
            setup_index = None

        if position_active and entry_index is not None and i > entry_index:
            if float(row["close"]) < float(stop_price) or float(row["close"]) >= float(target_price):
                position_active = False

        has_e = bool(position_active or entry_signal)
        e_days = i - entry_index if has_e and entry_index is not None else None
        current = float(row["close"])
        risk = ((entry_price - stop_price) / entry_price * 100) if has_e and entry_price and stop_price else None
        upside = float(row["upside_pct"]) if not pd.isna(row["upside_pct"]) else float("nan")
        weekly_ok = bool(row["weekly_ok"]) if not pd.isna(row["weekly_ok"]) else False
        middle_ok = bool(row["middle_recovery_ok"]) if not pd.isna(row["middle_recovery_ok"]) else False
        liquid_ok = bool(row["trading_value"] >= 100_000_000 and row["avg_trading_value_20d"] >= 50_000_000)
        stop_near = bool(has_e and stop_price and abs(current - stop_price) / stop_price * 100 <= 3)
        setup_good = bool(setup_active and buy_candidate and weekly_ok and middle_ok and upside >= 10 and liquid_ok)
        large_bear = bool(row["large_bearish_recent"])

        primary, flags = classify(
            weekly_ok=weekly_ok,
            middle_ok=middle_ok,
            has_e=has_e,
            setup_good=setup_good,
            e_days=e_days,
            risk_pct=risk,
            upside_pct=upside,
            current_price=current,
            entry_price=entry_price if has_e else None,
            stop_near=stop_near,
            large_bearish_recent=large_bear,
            liquid_ok=liquid_ok,
        )
        rows.append(
            {
                "i": i,
                "date": row["date"].date().isoformat(),
                "code": str(row["code"]),
                "name": str(row["name"]),
                "industry": industry,
                "open": float(row["open"]),
                "high": float(row["high"]),
                "low": float(row["low"]),
                "close": current,
                "primary": primary,
                "flags": flags,
                "score": int(row["score"]),
                "weekly_ok": "OK" if weekly_ok else "NG",
                "middle_recovery_ok": "OK" if middle_ok else "NG",
                "entry_signal": entry_signal,
                "e_days_elapsed": e_days,
                "entry_price": entry_price if has_e and entry_price else None,
                "stop_price": stop_price if has_e and stop_price else None,
                "target_price": target_price if has_e and target_price else None,
                "risk_pct": risk,
                "upside_pct": upside,
                "stop_near": stop_near,
                "large_bearish_recent": large_bear,
                "liquid_ok": liquid_ok,
            }
        )
    return rows


def failure_reasons(next_row: dict[str, object], signal_entry: float) -> list[str]:
    reasons = []
    if next_row["weekly_ok"] != "OK":
        reasons.append("weekly_ng")
    if next_row["middle_recovery_ok"] != "OK":
        reasons.append("middle_ng")
    if float(next_row["close"]) < signal_entry:
        reasons.append("e_price_break")
    risk = next_row["risk_pct"]
    if risk is None or float(risk) >= 10:
        reasons.append("risk_ge10")
    if float(next_row["upside_pct"]) < 10:
        reasons.append("upside_lt10")
    e_days = next_row["e_days_elapsed"]
    if e_days is None or not (0 <= int(e_days) <= 5):
        reasons.append("e_days_out")
    if bool(next_row["large_bearish_recent"]):
        reasons.append("large_bearish_recent")
    return reasons


def evaluate_trade(states: list[dict[str, object]], signal_pos: int, next_pos: int, max_days: int) -> TradeResult:
    signal = states[signal_pos]
    buy = states[next_pos]
    signal_entry = float(signal["entry_price"])
    buy_price = float(buy["close"])
    existing_stop = float(buy["stop_price"]) if buy["stop_price"] is not None else signal_entry * 0.92
    stop_price = max(existing_stop, buy_price * 0.92)
    target_price = buy_price * 1.10
    future = states[next_pos + 1 : next_pos + 1 + max_days]
    reasons = failure_reasons(buy, signal_entry)
    qualified = len(reasons) == 0

    exit_date = ""
    exit_reason = "open_recent"
    exit_price: float | str = ""
    exit_return: float | str = ""
    first_event = "none"
    holding_days: int | str = ""
    hit_plus_10 = False
    hit_stop = False

    if future:
        highs = [float(row["high"]) for row in future]
        lows = [float(row["low"]) for row in future]
        max_gain = pct(max(highs), buy_price)
        max_loss = pct(min(lows), buy_price)
    else:
        max_gain = max_loss = None

    ret_20d_close: float | str = ""
    if len(future) >= max_days:
        ret_20d_close = f2(pct(float(future[max_days - 1]["close"]), buy_price))

    for day, row in enumerate(future, start=1):
        low = float(row["low"])
        high = float(row["high"])
        # Same-day target and stop is counted as stop first by design.
        if low <= stop_price:
            exit_date = str(row["date"])
            exit_reason = "stop"
            exit_price = f2(stop_price)
            exit_return = f2(pct(stop_price, buy_price))
            first_event = "stop_first"
            holding_days = day
            hit_stop = True
            hit_plus_10 = high >= target_price
            break
        if high >= target_price:
            exit_date = str(row["date"])
            exit_reason = "take_profit"
            exit_price = f2(target_price)
            exit_return = f2(10.0)
            first_event = "+10_first"
            holding_days = day
            hit_plus_10 = True
            break

    confirmed = exit_reason != "open_recent" or len(future) >= max_days
    if exit_reason == "open_recent" and len(future) >= max_days:
        last = future[max_days - 1]
        exit_date = str(last["date"])
        exit_reason = "timeout_20d"
        exit_price = f2(float(last["close"]))
        exit_return = f2(pct(float(last["close"]), buy_price))
        holding_days = max_days

    if not hit_plus_10 and future:
        hit_plus_10 = any(float(row["high"]) >= target_price for row in future)
    if not hit_stop and future:
        hit_stop = any(float(row["low"]) <= stop_price for row in future)

    return TradeResult(
        signal_date=str(signal["date"]),
        buy_date=str(buy["date"]),
        code=str(signal["code"]),
        name=str(signal["name"]),
        industry=str(signal["industry"]),
        signal_close=float(signal["close"]),
        buy_price=buy_price,
        entry_price=signal_entry,
        stop_price=stop_price,
        target_price=target_price,
        risk_pct=float(buy["risk_pct"]) if buy["risk_pct"] is not None else float("nan"),
        upside_pct=float(buy["upside_pct"]),
        e_days_elapsed=int(buy["e_days_elapsed"]) if buy["e_days_elapsed"] is not None else -1,
        score=int(buy["score"]),
        weekly_ok=str(buy["weekly_ok"]),
        middle_recovery_ok=str(buy["middle_recovery_ok"]),
        large_bearish_recent=bool(buy["large_bearish_recent"]),
        next_day_qualified=qualified,
        failed_reason=";".join(reasons),
        exit_date=exit_date,
        exit_reason=exit_reason,
        exit_price=exit_price,
        exit_return_pct=exit_return,
        ret_20d_close_pct=ret_20d_close,
        max_gain_pct=f2(max_gain),
        max_loss_pct=f2(max_loss),
        hit_plus_10=hit_plus_10,
        hit_minus_8_or_stop=hit_stop,
        first_event=first_event,
        holding_days=holding_days,
        confirmed_20d=confirmed,
    )


def build_trade_results(input_path: Path) -> tuple[list[TradeResult], dict[str, object]]:
    industry_map = load_industry_map()
    df = pd.read_csv(input_path, parse_dates=["date"], dtype={"code": str}, low_memory=False)
    trades: list[TradeResult] = []
    metadata = {
        "data_start": df["date"].min().date().isoformat(),
        "data_end": df["date"].max().date().isoformat(),
        "code_count": int(df["code"].nunique()),
        "row_count": int(len(df)),
        "industry_mapped": bool(industry_map),
    }
    for code, raw in df.groupby("code", sort=False):
        industry = industry_map.get(str(code), "業種不明")
        states = state_rows_for_code(raw, industry)
        for pos, state in enumerate(states[:-1]):
            if "A'" not in state["flags"]:
                continue
            if state["e_days_elapsed"] != 0:
                continue
            if state["entry_price"] is None:
                continue
            trades.append(evaluate_trade(states, pos, pos + 1, 20))
    return trades, metadata


def float_or_none(value: object) -> float | None:
    if value in ("", None):
        return None
    try:
        if isinstance(value, float) and math.isnan(value):
            return None
        return float(value)
    except ValueError:
        return None


def confirmed(trades: list[TradeResult]) -> list[TradeResult]:
    return [trade for trade in trades if trade.next_day_qualified and trade.confirmed_20d and float_or_none(trade.exit_return_pct) is not None]


def max_consecutive_losses(returns: list[float]) -> int:
    best = current = 0
    for ret in returns:
        if ret < 0:
            current += 1
            best = max(best, current)
        else:
            current = 0
    return best


def max_drawdown_pct(returns: list[float]) -> float:
    equity = 1.0
    peak = 1.0
    max_dd = 0.0
    for ret in returns:
        equity *= 1 + ret / 100
        peak = max(peak, equity)
        dd = (equity / peak - 1) * 100
        max_dd = min(max_dd, dd)
    return max_dd


def profit_factor(returns: list[float]) -> float | None:
    gains = sum(ret for ret in returns if ret > 0)
    losses = -sum(ret for ret in returns if ret < 0)
    if losses == 0:
        return None
    return gains / losses


def summary_stats(trades: list[TradeResult]) -> dict[str, object]:
    all_count = len(trades)
    q = [trade for trade in trades if trade.next_day_qualified]
    c = confirmed(trades)
    returns = [float(trade.exit_return_pct) for trade in c]
    losses = [float(trade.max_loss_pct) for trade in c if float_or_none(trade.max_loss_pct) is not None]
    return {
        "signals": all_count,
        "qualified_count": len(q),
        "confirmed_count": len(c),
        "avg_return_pct": sum(returns) / len(returns) if returns else None,
        "median_return_pct": pd.Series(returns).median() if returns else None,
        "plus_rate_pct": sum(1 for ret in returns if ret > 0) / len(returns) * 100 if returns else None,
        "hit_plus_10_rate_pct": sum(1 for trade in c if trade.hit_plus_10) / len(c) * 100 if c else None,
        "hit_stop_rate_pct": sum(1 for trade in c if trade.hit_minus_8_or_stop) / len(c) * 100 if c else None,
        "avg_max_loss_pct": sum(losses) / len(losses) if losses else None,
        "median_max_loss_pct": pd.Series(losses).median() if losses else None,
        "worst10_return_pct": pd.Series(returns).quantile(0.10) if returns else None,
        "max_consecutive_losses": max_consecutive_losses(returns),
        "max_drawdown_pct": max_drawdown_pct(returns),
        "pf": profit_factor(returns),
        "expectancy_pct": sum(returns) / len(returns) if returns else None,
    }


def bucket_price(price: float) -> str:
    if price < 1000:
        return "〜1000円"
    if price < 3000:
        return "1000〜3000円"
    if price < 5000:
        return "3000〜5000円"
    if price < 10000:
        return "5000〜10000円"
    return "10000円以上"


def bucket_risk(risk: float) -> str:
    if risk <= 6:
        return "〜6%"
    if risk < 8:
        return "6〜8%"
    return "8〜10%"


def bucket_e_days(days: int) -> str:
    if days <= 1:
        return "翌日確認(E1)"
    if days <= 3:
        return "E2〜3"
    return "E4〜5"


def grouped_summary(trades: list[TradeResult], key_fn) -> list[dict[str, object]]:
    rows = []
    q = [trade for trade in trades if trade.next_day_qualified]
    groups: dict[str, list[TradeResult]] = {}
    for trade in q:
        groups.setdefault(str(key_fn(trade)), []).append(trade)
    for key, items in sorted(groups.items()):
        stats = summary_stats(items)
        rows.append({"bucket": key, **stats})
    return rows


def format_pct(value: object) -> str:
    if value is None or value == "":
        return "-"
    if isinstance(value, float) and math.isnan(value):
        return "-"
    return f"{float(value):.2f}%"


def format_num(value: object) -> str:
    if value is None or value == "":
        return "-"
    if isinstance(value, float) and math.isnan(value):
        return "-"
    return f"{float(value):.2f}"


def md_table(headers: list[str], rows: list[list[object]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "| " + " | ".join(["---"] * len(headers)) + " |"]
    for row in rows:
        lines.append("| " + " | ".join(str(item).replace("|", "\\|") for item in row) + " |")
    return "\n".join(lines)


def stats_table_rows(rows: list[dict[str, object]], label_col: str = "bucket") -> list[list[object]]:
    return [
        [
            row[label_col],
            row["qualified_count"],
            row["confirmed_count"],
            format_pct(row["avg_return_pct"]),
            format_pct(row["plus_rate_pct"]),
            format_pct(row["hit_plus_10_rate_pct"]),
            format_pct(row["hit_stop_rate_pct"]),
            format_pct(row["avg_max_loss_pct"]),
            format_pct(row["median_max_loss_pct"]),
            format_pct(row["worst10_return_pct"]),
            row["max_consecutive_losses"],
            format_pct(row["max_drawdown_pct"]),
            format_num(row["pf"]),
            format_pct(row["expectancy_pct"]),
        ]
        for row in rows
    ]


def write_validation_csv(path: Path, trades: list[TradeResult]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(TradeResult.__dataclass_fields__.keys()))
        writer.writeheader()
        for trade in trades:
            writer.writerow(trade.__dict__)


def simulate_position_sizing(trades: list[TradeResult]) -> list[dict[str, object]]:
    confirmed_trades = sorted(confirmed(trades), key=lambda item: (item.buy_date, item.code))
    schemes = [
        ("20株固定", "fixed_shares", 20),
        ("40株固定", "fixed_shares", 40),
        ("100株固定", "fixed_shares", 100),
        ("10万円固定", "fixed_amount", 100_000),
        ("20万円固定", "fixed_amount", 200_000),
        ("最大損失1万円", "risk_budget", 10_000),
        ("最大損失2万円", "risk_budget", 20_000),
    ]
    output = []
    for name, mode, value in schemes:
        equity = 1_000_000.0
        peak = equity
        max_dd = 0.0
        pnl_values = []
        taken = skipped = 0
        loss_streak = best_loss_streak = 0
        worst_pnl = None
        for trade in confirmed_trades:
            buy_price = float(trade.buy_price)
            risk_per_share = max(buy_price - float(trade.stop_price), 0.0)
            if mode == "fixed_shares":
                shares = int(value)
            elif mode == "fixed_amount":
                shares = int(float(value) // buy_price)
            else:
                shares = int(float(value) // risk_per_share) if risk_per_share > 0 else 0
            affordable = int(equity // buy_price)
            shares = min(shares, affordable)
            if shares <= 0:
                skipped += 1
                continue
            pnl = shares * buy_price * float(trade.exit_return_pct) / 100
            equity += pnl
            peak = max(peak, equity)
            max_dd = min(max_dd, (equity / peak - 1) * 100)
            pnl_values.append(pnl)
            taken += 1
            worst_pnl = pnl if worst_pnl is None else min(worst_pnl, pnl)
            if pnl < 0:
                loss_streak += 1
                best_loss_streak = max(best_loss_streak, loss_streak)
            else:
                loss_streak = 0
        wins = [pnl for pnl in pnl_values if pnl > 0]
        losses = [pnl for pnl in pnl_values if pnl < 0]
        pf = (sum(wins) / -sum(losses)) if losses else None
        output.append(
            {
                "scheme": name,
                "initial_capital": 1_000_000,
                "final_equity": round(equity, 2),
                "total_return_pct": round((equity / 1_000_000 - 1) * 100, 2),
                "trades_taken": taken,
                "trades_skipped": skipped,
                "win_rate_pct": round(len(wins) / taken * 100, 2) if taken else "",
                "avg_pnl_yen": round(sum(pnl_values) / taken, 2) if taken else "",
                "worst_pnl_yen": round(worst_pnl, 2) if worst_pnl is not None else "",
                "max_drawdown_pct": round(max_dd, 2),
                "max_consecutive_losses": best_loss_streak,
                "pf": round(pf, 2) if pf is not None else "",
            }
        )
    return output


def write_simulation_csv(path: Path, rows: list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()) if rows else [])
        writer.writeheader()
        writer.writerows(rows)


def write_reports(args: argparse.Namespace, trades: list[TradeResult], metadata: dict[str, object], sim_rows: list[dict[str, object]]) -> None:
    q = [trade for trade in trades if trade.next_day_qualified]
    overall = summary_stats(trades)
    year_rows = grouped_summary(trades, lambda trade: trade.buy_date[:4])
    price_rows = grouped_summary(trades, lambda trade: bucket_price(trade.buy_price))
    risk_rows = grouped_summary(trades, lambda trade: bucket_risk(trade.risk_pct))
    e_rows = grouped_summary(trades, lambda trade: bucket_e_days(trade.e_days_elapsed))
    industry_rows = grouped_summary(trades, lambda trade: trade.industry)

    short_comparison = ""
    if args.short_validation.exists():
        try:
            short = pd.read_csv(args.short_validation)
            cols = [
                "group",
                "count",
                "realized_20d_count",
                "avg_ret_20d_pct",
                "plus_rate_pct",
                "hit_plus_10_rate_pct",
                "hit_minus_8_rate_pct",
                "avg_max_loss_pct",
            ]
            short = short[[col for col in cols if col in short.columns]]
            short_comparison = md_table(list(short.columns), short.fillna("").astype(str).values.tolist())
        except Exception:
            short_comparison = "短期検証CSVを読み込めませんでした。"

    headers = [
        "区分",
        "条件一致件数",
        "20日確定件数",
        "20日平均",
        "プラス率",
        "+10%到達率",
        "-8%/損切り到達率",
        "平均最大含み損",
        "中央値最大含み損",
        "ワースト10%",
        "最大連敗",
        "最大DD",
        "PF",
        "期待値",
    ]
    lines = [
        "# A’翌日維持確認ルール 長期検証",
        "",
        "## 検証条件",
        "",
        f"- データ期間: {metadata['data_start']}〜{metadata['data_end']}",
        f"- 対象銘柄数: {metadata['code_count']}",
        f"- 日足行数: {metadata['row_count']}",
        f"- 業種マッピング: {'JPX 33業種を使用' if metadata.get('industry_mapped') else '取得不可のため業種不明'}",
        "- A’発生日の翌営業日に、E価格維持・中期回復OK・週足OK・risk<10・upside>=10・直近大陰線なし・E経過0〜5日を確認。",
        "- 買値は翌営業日の終値。利確は+10%、損切りは-8%または既存ロジックの損切り価格の近い方。保有期限は20営業日。同日到達は損切り優先。",
        "",
        "## 全体成績",
        "",
        md_table(headers, stats_table_rows([{"bucket": "全体", **overall}])),
        "",
        "## 年別成績",
        "",
        md_table(headers, stats_table_rows(year_rows)),
        "",
        "## 株価帯別成績",
        "",
        md_table(headers, stats_table_rows(price_rows)),
        "",
        "## risk_pct別成績",
        "",
        md_table(headers, stats_table_rows(risk_rows)),
        "",
        "## E経過日数別成績",
        "",
        md_table(headers, stats_table_rows(e_rows)),
        "",
        "## 業種別成績",
        "",
        md_table(headers, stats_table_rows(industry_rows)),
        "",
        "## 短期検証との比較",
        "",
        short_comparison or "短期検証CSVがありません。",
        "",
        "## 暫定結論",
        "",
        f"- A’発生日は {len(trades)} 件、翌日維持確認を満たしたものは {len(q)} 件でした。",
        f"- 20日成績確定ベースの平均リターンは {format_pct(overall['avg_return_pct'])}、プラス率は {format_pct(overall['plus_rate_pct'])}、PFは {format_num(overall['pf'])} です。",
        "- 直近1年だけではなく長期でも年別成績を確認し、特定年への偏りと最大DDを見て判断します。",
    ]
    args.validation_report.parent.mkdir(parents=True, exist_ok=True)
    args.validation_report.write_text("\n".join(lines) + "\n", encoding="utf-8")

    sim_headers = [
        "方式",
        "最終資産",
        "総リターン",
        "取引数",
        "スキップ",
        "勝率",
        "平均損益",
        "最大損失",
        "最大DD",
        "最大連敗",
        "PF",
    ]
    sim_lines = [
        "# A’翌日維持確認ルール ロット別資金シミュレーション",
        "",
        "- 初期資金は100万円。シグナルは日付順に単純逐次処理し、同時保有制約や手数料・税金は未考慮です。",
        "- 固定株数は必要資金が口座残高を超える場合スキップします。",
        "- 可変株数は損切り価格までの想定損失額が1万円または2万円以内になるよう株数を決めます。",
        "",
        md_table(
            sim_headers,
            [
                [
                    row["scheme"],
                    f"{row['final_equity']:,.0f}円",
                    format_pct(row["total_return_pct"]),
                    row["trades_taken"],
                    row["trades_skipped"],
                    format_pct(row["win_rate_pct"]),
                    f"{row['avg_pnl_yen']:,.0f}円" if row["avg_pnl_yen"] != "" else "-",
                    f"{row['worst_pnl_yen']:,.0f}円" if row["worst_pnl_yen"] != "" else "-",
                    format_pct(row["max_drawdown_pct"]),
                    row["max_consecutive_losses"],
                    row["pf"] if row["pf"] != "" else "-",
                ]
                for row in sim_rows
            ],
        ),
        "",
        "## 安全性評価",
        "",
        "- 100株固定は高株価銘柄で必要資金と1回あたり損失が大きくなりやすいため、100万円口座では安全性評価を最優先に確認する必要があります。",
        "- 安全性は総リターンだけでなく、最大DD、最大損失、スキップ件数、最大連敗を合わせて評価します。",
    ]
    args.simulation_report.parent.mkdir(parents=True, exist_ok=True)
    args.simulation_report.write_text("\n".join(sim_lines) + "\n", encoding="utf-8")


def main() -> None:
    args = parse_args()
    trades, metadata = build_trade_results(args.input)
    write_validation_csv(args.validation_csv, trades)
    sim_rows = simulate_position_sizing(trades)
    write_simulation_csv(args.simulation_csv, sim_rows)
    write_reports(args, trades, metadata, sim_rows)
    stats = summary_stats(trades)
    print(f"data_start: {metadata['data_start']}")
    print(f"data_end: {metadata['data_end']}")
    print(f"code_count: {metadata['code_count']}")
    print(f"a_prime_signal_count: {len(trades)}")
    print(f"qualified_count: {stats['qualified_count']}")
    print(f"confirmed_count: {stats['confirmed_count']}")
    print(f"avg_return_pct: {format_pct(stats['avg_return_pct'])}")
    print(f"plus_rate_pct: {format_pct(stats['plus_rate_pct'])}")
    print(f"pf: {format_num(stats['pf'])}")
    print(f"validation_report: {args.validation_report}")
    print(f"simulation_report: {args.simulation_report}")


if __name__ == "__main__":
    main()
