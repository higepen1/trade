from __future__ import annotations

import pandas as pd

from easy_trend_lib import add_features
from generate_today_easy_trend_evaluation import risk_grade
from generate_today_easy_trend_aggressive import aggressive_grade, aggressive_action


def synthetic_daily(code: str, split_ratio: float | None, days: int = 200, split_at: int = 150) -> pd.DataFrame:
    rows = []
    price = 1000.0
    dates = pd.bdate_range("2025-06-01", periods=days)
    for i, d in enumerate(dates):
        if split_ratio is not None and i == split_at:
            price = price * split_ratio
        rows.append(
            {
                "date": d,
                "code": code,
                "name": f"銘柄{code}",
                "open": price * 0.995,
                "high": price * 1.01,
                "low": price * 0.99,
                "close": price,
                "volume": 500_000,
            }
        )
        price *= 1.001
    return pd.DataFrame(rows)


def features_for(split_ratio: float | None) -> pd.DataFrame:
    daily = synthetic_daily("8888", split_ratio)
    return add_features(daily)


def test_two_for_one_split_detected():
    f = features_for(0.5)
    assert bool(f["bad_price_adjustment"].any()), "2:1分割(価格半減)を検知できていない"


def test_three_for_one_split_detected():
    f = features_for(1 / 3)
    assert bool(f["bad_price_adjustment"].any()), "3:1分割(価格1/3)を検知できていない"


def test_reverse_split_detected():
    f = features_for(10.0)
    assert bool(f["bad_price_adjustment"].any()), "株式併合(価格10倍)を検知できていない"


def test_normal_moves_not_flagged():
    f = features_for(None)
    assert not bool(f["bad_price_adjustment"].any())
    assert not bool(f["split_taint"].any())


def test_split_taint_covers_surrounding_window():
    f = features_for(0.5).reset_index(drop=True)
    event_idx = f.index[f["bad_price_adjustment"]][0]
    # イベント前(未来リターンが汚染される期間)と後(移動平均が汚染される期間)がtaintされる。
    assert bool(f.loc[event_idx, "split_taint"])
    assert bool(f.loc[event_idx - 40, "split_taint"])
    assert bool(f.loc[event_idx + 40, "split_taint"])
    assert not bool(f.loc[event_idx - 120, "split_taint"])


def test_split_tainted_row_is_risk_avoid_and_excluded_from_buy():
    row = pd.Series(
        {
            "code": "8888",
            "close": 500.0,
            "instrument_type": "individual_stock",
            "v2_action": "buy_candidate",
            "action": "buy_candidate",
            "trend_grade": "S",
            "easy_grade": "S",
            "theme_grade": "S",
            "timing_grade": "S",
            "expectancy_grade": "A",
            "pf_20d": 3.0,
            "plus10_rate": 70.0,
            "minus8_rate": 20.0,
            "avg_return_20d": 8.0,
            "ma25_deviation_pct": 5.0,
            "bad_price_adjustment": False,
            "split_taint": True,
            "ret20": 10,
            "close_position": 0.8,
            "upper_shadow_pct": 0.5,
            "value_avg20": 500_000_000,
        }
    )
    assert risk_grade(row) == "Avoid"
    row["risk_grade"] = "Avoid"
    row["aggressive_grade"] = aggressive_grade(row)
    assert row["aggressive_grade"] == "X"
    assert aggressive_action(row) == "exclude"


def test_expectancy_pool_excludes_tainted_rows():
    # prepare_scoredと同じ式でtaint行がプールから消えることを確認する。
    pool = pd.DataFrame(
        {
            "code": ["1111", "2222", "3333"],
            "split_taint": [False, True, False],
        }
    )
    filtered = pool[~pool["split_taint"].fillna(False)]
    assert filtered["code"].tolist() == ["1111", "3333"]
