# Claude File Reading Order

Claudeには以下の順で読ませてください。

1. `00_review_request_for_claude.md`
2. `01_strategy_summary.md`
3. `02_code_map.md`
4. `03_logic_inventory.md`
5. `04_backtest_and_expectancy_summary.md`
6. `05_notification_review_material.md`
7. `06_recent_incident_data_date_mismatch.md`
8. `07_test_and_quality_check.md`
9. 主要コードファイル
10. 最新output
11. 最新logs
12. tests

## 主要コードファイル

優先して読むべきコード:

1. `run_easy_trend_daily_and_notify.py`
2. `build_top2000_universe.py`
3. `generate_today_easy_trend_aggressive.py`
4. `generate_today_easy_trend_evaluation.py`
5. `analyze_easy_trend_historical_expectancy.py`
6. `easy_trend_lib.py`
7. `validate_easy_trend_aggressive_exit.py`

## 最新output

1. `output/daily_slack_report_2026-07-02.md`
2. `output/today_easy_trend_aggressive_2026-07-02.md`
3. `output/today_easy_trend_evaluation_2026-07-02.md`
4. `output/easy_trend_historical_expectancy_2026-07-02.md`
5. `output/easy_trend_theme_ranking_2026-07-02.md`
6. `output/easy_trend_aggressive_exit_validation.md`
7. `output/easy_trend_recovery_after_drawdown.md`
8. `output/top2000_universe_build_report.md`

## 最新logs

1. `logs/easy_trend_daily.log`
2. `logs/easy_trend_daily.err.log`
3. `logs/launchd_easy_trend_daily.out.log`

## tests

`tests/`配下を全体確認してください。特に、現在のテストが今回のデータ鮮度事故を直接防げない点を確認してください。
