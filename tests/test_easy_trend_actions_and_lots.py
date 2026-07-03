from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

import generate_today_easy_trend_aggressive as agg
import run_easy_trend_daily_and_notify as notify
from easy_trend_lib import (
    GRADE_RANK,
    MONSTER_STOP_PCT,
    RISK_TIER_LOSSES,
    TREND_STOP_PCT,
    current_risk_tier,
    fixed_stop_lot,
    grade_sort_key,
)


def base_row(**overrides) -> pd.Series:
    row = {
        "code": "9999",
        "name": "テスト銘柄",
        "close": 1000.0,
        "instrument_type": "individual_stock",
        "risk_grade": "Low",
        "action": "buy_candidate",
        "v2_action": "buy_candidate",
        "trend_grade": "S",
        "easy_grade": "S",
        "theme_grade": "S",
        "timing_grade": "S",
        "expectancy_grade": "A",
        "pf_20d": 2.6,
        "plus10_rate": 70.0,
        "minus8_rate": 30.0,
        "avg_return_20d": 8.0,
        "ma25_deviation_pct": 5.0,
        "final_grade": "S",
    }
    row.update(overrides)
    return pd.Series(row)


def action_of(row: pd.Series) -> str:
    row = row.copy()
    row["aggressive_grade"] = agg.aggressive_grade(row)
    return agg.aggressive_action(row)


class TestMonsterGating:
    def test_full_conditions_become_monster(self):
        assert action_of(base_row()) == "monster_buy_candidate"

    def test_monster_requires_base_conditions_easy_grade(self):
        # Trend S / Theme S / Expectancy A / PF2.6でも、Easy Bで基礎条件を満たさなければMonsterにならない。
        row = base_row(easy_grade="B")
        assert action_of(row) == "aggressive_no_trade"

    def test_monster_requires_base_conditions_avg_return(self):
        row = base_row(avg_return_20d=4.0)
        assert action_of(row) == "aggressive_no_trade"

    def test_buy_candidate_without_monster_conditions(self):
        row = base_row(theme_grade="A", expectancy_grade="B", pf_20d=2.1, plus10_rate=62.0)
        assert action_of(row) == "aggressive_buy_candidate"

    def test_special_watch_is_excluded(self):
        row = base_row(v2_action="special_watch")
        assert action_of(row) == "exclude"

    def test_inverse_etf_is_excluded(self):
        row = base_row(v2_action="excluded_inverse_etf", instrument_type="inverse_etf")
        assert action_of(row) == "exclude"

    def test_risk_avoid_is_excluded(self):
        row = base_row(risk_grade="Avoid")
        assert action_of(row) == "exclude"

    def test_overheat_becomes_watch_not_buy(self):
        row = base_row(ma25_deviation_pct=30.0)
        assert action_of(row) == "aggressive_watch"


class TestNotifySideNeverPromotes:
    def test_no_trade_never_becomes_buy_candidate(self):
        # PF・Themeが高くてもaction=no_tradeなら通知側で買い候補にしない。
        row = base_row()
        row["aggressive_action"] = "aggressive_no_trade"
        assert notify.classify_aggressive(row) == "Aggressive No Trade"
        assert notify.buy_judgement(row) != "買い候補"

    def test_exclude_never_becomes_buy_candidate(self):
        row = base_row(risk_grade="Avoid")
        row["aggressive_action"] = "exclude"
        assert notify.classify_aggressive(row) == "対象外"
        assert notify.buy_judgement(row) != "買い候補"

    def test_missing_action_is_out_of_scope(self):
        row = base_row()
        row["aggressive_action"] = float("nan")
        assert notify.classify_aggressive(row) == "対象外"
        assert notify.buy_judgement(row) != "買い候補"

    def test_buy_action_becomes_buy_candidate(self):
        row = base_row()
        row["aggressive_action"] = "aggressive_buy_candidate"
        assert notify.classify_aggressive(row) == "Aggressive Buy Candidate"
        assert notify.buy_judgement(row) == "買い候補"

    def test_monster_action_becomes_monster(self):
        row = base_row()
        row["aggressive_action"] = "monster_buy_candidate"
        assert notify.classify_aggressive(row) == "Monster Trend Candidate"
        assert notify.buy_judgement(row) == "買い候補"
        assert notify.is_monster_row(row) is True

    def test_buy_action_with_risk_high_is_demoted(self):
        # 安全フィルタは降格のみ。Risk Highのbuy actionは買い候補に出さない。
        row = base_row(risk_grade="High")
        row["aggressive_action"] = "aggressive_buy_candidate"
        assert notify.buy_judgement(row) == "買わない"


class TestLotConsistency:
    def test_stop15_shares(self):
        label, shares, _ = fixed_stop_lot(1000, 10_000, 0.15)
        assert shares == 66
        assert shares <= 66
        assert "66株" in label

    def test_stop20_shares(self):
        label, shares, _ = fixed_stop_lot(1000, 10_000, 0.20)
        assert shares == 50
        assert "50株" in label

    def test_budget_exceeded_returns_miokuri(self):
        label, shares, loss = fixed_stop_lot(200_000, 10_000, 0.15)
        assert shares == 0
        assert label.startswith("見送り")
        assert "予算超過" in label
        assert loss == pytest.approx(30_000)

    def test_slack_lot_matches_report_lot_normal(self):
        df = pd.DataFrame([base_row(theme_grade="A", expectancy_grade="B", pf_20d=2.1, plus10_rate=62.0).to_dict()])
        out = agg.add_aggressive(df)
        assert out.iloc[0]["aggressive_action"] == "aggressive_buy_candidate"
        slack_plan = notify.lot_plan(out.iloc[0], monster=False)
        assert out.iloc[0]["aggressive_lot_10k"] == slack_plan["lot_10k"]
        assert out.iloc[0]["aggressive_lot_20k"] == slack_plan["lot_20k"]

    def test_slack_lot_matches_report_lot_monster(self):
        df = pd.DataFrame([base_row().to_dict()])
        out = agg.add_aggressive(df)
        assert out.iloc[0]["aggressive_action"] == "monster_buy_candidate"
        slack_plan = notify.lot_plan(out.iloc[0], monster=True)
        assert out.iloc[0]["aggressive_lot_10k"] == slack_plan["lot_10k"]
        expected_label, _, _ = fixed_stop_lot(1000, 10_000, MONSTER_STOP_PCT)
        assert out.iloc[0]["aggressive_lot_10k"] == expected_label

    def test_lot_plan_uses_matching_stop_lines(self):
        row = base_row()
        plan_normal = notify.lot_plan(row, monster=False)
        plan_monster = notify.lot_plan(row, monster=True)
        assert plan_normal["stop_line"] == "850"
        assert plan_monster["stop_line"] == "800"
        label_normal, _, _ = fixed_stop_lot(1000, 10_000, TREND_STOP_PCT)
        assert plan_normal["lot_10k"] == label_normal

    def test_tier_lot_plan(self):
        row = base_row()
        tier1 = notify.lot_plan(row, monster=False, risk_tier=1)
        tier2_monster = notify.lot_plan(row, monster=True, risk_tier=2)
        assert "133株" in tier1["lot_10k"]  # Tier1 normal 2万円 / (1000*15%)
        assert "400株" in tier2_monster["lot_30k"]  # Tier2 monster 8万円 / (1000*20%)


class TestEarnedRiskTier:
    def closed_log(self, returns: list[float]) -> pd.DataFrame:
        return pd.DataFrame(
            [
                {
                    "entry_date": "2026-01-01",
                    "code": str(1000 + i),
                    "status": "closed",
                    "exit_date": f"2026-02-{i:02d}",
                    "exit_reason": "target" if ret > 0 else "stop",
                    "return_pct": ret,
                }
                for i, ret in enumerate(returns, start=1)
            ]
        )

    def test_tier_boundaries(self):
        assert current_risk_tier(self.closed_log([10] * 19))[0] == 0
        assert current_risk_tier(self.closed_log([3, -2] * 10))[0] == 1  # PF 1.50
        assert current_risk_tier(self.closed_log([2.98, -2] * 10))[0] == 0  # PF 1.49
        assert current_risk_tier(self.closed_log([3, -2] * 20))[0] == 1  # 40件だがPF 1.50
        assert current_risk_tier(self.closed_log([4, -2] * 20))[0] == 2  # PF 2.00

    def test_downgrade_recent20_pf_priority(self):
        # 全期間ではTier2条件を満たすが、直近20件PF<1なので1段階降格。
        returns = [10] * 30 + [-2] * 11 + [1] * 9
        tier, reason = current_risk_tier(self.closed_log(returns))
        assert tier == 1
        assert "直近20件PF" in reason

    def test_downgrade_losing_streak(self):
        returns = [10] * 35 + [-1] * 5
        tier, reason = current_risk_tier(self.closed_log(returns))
        assert tier == 1
        assert "直近の連敗 5" in reason

    def test_data_anomaly_excluded(self):
        df = self.closed_log([10] * 19)
        df.loc[len(df)] = {
            "entry_date": "2026-01-01",
            "code": "9999",
            "status": "closed",
            "exit_date": "2026-03-01",
            "exit_reason": "data_anomaly",
            "return_pct": 100,
        }
        tier, reason = current_risk_tier(df)
        assert tier == 0
        assert "19/20" in reason

    def test_no_manual_override_route(self):
        source = Path("easy_trend_lib.py").read_text(encoding="utf-8") + Path("run_easy_trend_daily_and_notify.py").read_text(encoding="utf-8")
        assert "RISK_TIER_OVERRIDE" not in source
        assert "EASY_TREND_RISK_TIER" not in source


class TestGradeSort:
    def test_grade_rank_order(self):
        assert GRADE_RANK["S"] < GRADE_RANK["A"] < GRADE_RANK["B"] < GRADE_RANK["C"] < GRADE_RANK["D"] < GRADE_RANK["X"]

    def test_sorted_by_key(self):
        grades = ["A", "X", "S", "C", "B", "D"]
        assert sorted(grades, key=grade_sort_key) == ["S", "A", "B", "C", "D", "X"]

    def test_unknown_grade_sorts_last(self):
        assert grade_sort_key("?") > GRADE_RANK["X"]

    def test_dataframe_sort_puts_s_first(self):
        df = pd.DataFrame({"aggressive_grade": ["A", "S", "B"], "pf_20d": [9.0, 2.5, 1.0]})
        df["rank"] = df["aggressive_grade"].map(grade_sort_key)
        ordered = df.sort_values(["rank", "pf_20d"], ascending=[True, False])["aggressive_grade"].tolist()
        assert ordered == ["S", "A", "B"]


class TestAggressiveSignalsPreferS:
    def test_daily_pick_prefers_s_over_a(self, monkeypatch):
        import validate_easy_trend_aggressive_exit as v

        pool = pd.DataFrame(
            {
                "date": pd.to_datetime(["2026-07-01", "2026-07-01"]),
                "code": ["1111", "2222"],
                "name": ["A銘柄", "S銘柄"],
                "instrument_type": ["individual_stock", "individual_stock"],
                "risk_grade": ["Low", "Low"],
                "v2_action": ["buy_candidate", "buy_candidate"],
                "trend_grade": ["S", "S"],
                "easy_grade": ["S", "S"],
                "theme_grade": ["S", "S"],
                "theme": ["半導体", "半導体"],
                "easy_trend_score": [95, 85],
                "future_return_20d": [1.0, 1.0],
            }
        )

        def fake_prior(x: pd.DataFrame) -> pd.DataFrame:
            out = x.copy()
            # A銘柄はPFが高いがGrade A、S銘柄はGrade S。SがAより優先されるべき。
            out["prior_match_count"] = [30, 30]
            out["prior_expectancy_grade"] = ["A", "S"]
            out["prior_pf_20d"] = [9.9, 3.0]
            out["prior_plus10_rate"] = [70.0, 70.0]
            out["prior_minus8_rate"] = [20.0, 20.0]
            out["prior_avg_return_20d"] = [8.0, 8.0]
            return out

        monkeypatch.setattr(v, "add_prior_expectancy", fake_prior)
        sigs = v.aggressive_signals(pool)
        assert len(sigs) == 1
        assert sigs.iloc[0]["code"] == "2222"
        assert sigs.iloc[0]["prior_expectancy_grade"] == "S"
