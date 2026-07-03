# Raw Evidence Index

## 参照したファイル一覧

### ドキュメント

- `README.md`: Easy Trend v2の正式方針、出口検証の概要、100株固定禁止。
- `docs/easy_trend_daily_operation_manual.md`: 日次運用手順、TradingView確認、候補の扱い。
- `docs/com.easytrend.daily.plist.example`: 平日17:00のlaunchd設定例。
- `scripts/run_easy_trend_daily.sh`: 日次実行シェル、環境読み込み、ログ出力。

### 主要コード

- `build_top2000_universe.py`: Top2000日足取得、部分取得失敗時の既存保護、増分更新、安全弁。
- `run_easy_trend_daily_and_notify.py`: 日次実行、データ鮮度、通知本文、エラー通知、ロット通知。
- `generate_today_easy_trend_aggressive.py`: Aggressive Grade/Action、ロット列、候補出力。
- `generate_today_easy_trend_evaluation.py`: Trend/Easy/Timing/Theme/Risk/Final Grade、テーマランキング。
- `analyze_easy_trend_historical_expectancy.py`: 類似局面、未来リターン、PF、到達率、Expectancy Grade。
- `easy_trend_lib.py`: 特徴量、ETF/special_watch除外、v2 filter、基礎スコア、recommended_lot、exit/backtest共通。
- `validate_easy_trend_aggressive_exit.py`: Trend Risk 15、MA Trend Hold、Monsterなどの出口検証。

## 重要な関数名

- `build_top2000_universe.py`: `should_keep_existing`, `try_incremental_existing_update`, `merge_incremental_rows`, `write_partial_fetch_report`
- `run_easy_trend_daily_and_notify.py`: `expected_latest_data_date`, `latest_data_status`, `read_outputs`, `lot_plan`, `classify_aggressive`, `buy_judgement`, `make_report`, `build_slack_summary`, `error_report`
- `generate_today_easy_trend_aggressive.py`: `base_conditions`, `aggressive_grade`, `aggressive_action`, `add_aggressive`
- `generate_today_easy_trend_evaluation.py`: `trend_grade`, `easy_grade`, `timing_grade`, `theme_grade`, `risk_grade`, `final_grade`, `merge_expectancy`
- `analyze_easy_trend_historical_expectancy.py`: `add_future_outcomes`, `similarity`, `expectancy_grade`, `compute_expectancy`
- `easy_trend_lib.py`: `add_features`, `instrument_type`, `special_watch_flag`, `apply_v2_filters`, `score_row`, `recommended_lot`

## 重要な出力ファイル

- `output/today_easy_trend_aggressive_2026-07-02.md/csv`
- `output/today_easy_trend_evaluation_2026-07-02.md/csv`
- `output/easy_trend_historical_expectancy_2026-07-02.md/csv`
- `output/easy_trend_theme_ranking_2026-07-02.md`
- `output/daily_slack_report_2026-07-02.md/json`
- `output/easy_trend_aggressive_exit_validation.md/csv`
- `output/easy_trend_recovery_after_drawdown.md`
- `output/top2000_universe_build_report.md`

## 最新レポート要約

- `daily_slack_report_2026-07-02.md`: 最新日2026-07-02、最新日データ件数1987、Buy 0、Monster 0、Watch 0、今日の行動ノートレ。
- `easy_trend_aggressive_exit_validation.md`: Trend Risk 15は21件、平均+11.52%、勝率66.67%、PF4.56。MA Trend Holdは22件、平均+8.77%、PF4.45。Monsterは10件、平均+17.91%、PF5.35。
- `easy_trend_recovery_after_drawdown.md`: -8%到達後の+10復活率71.74%、+20復活率65.22%。

## 最新ログ要約

- `logs/easy_trend_daily.log`: 2026-07-02 17時台に`partial_fetch_universe=332 ... kept_existing=1`、その後2026-06-30データで通常通知成功。18時台に出力不足エラー、JSON日付エラー、その後2026-07-02レポート保存成功。
- `logs/easy_trend_daily.err.log`: 旧パス参照のlaunchdエラー履歴あり。
- `logs/launchd_easy_trend_daily.out.log`: 実質空。

## テストファイル

- `tests/test_backtest.py`
- `tests/test_compare_trade_patterns.py`
- `tests/test_entry_backtest.py`
- `tests/test_fetch_yfinance_jp.py`
- `tests/test_paper_trade_log.py`
- `tests/test_paper_trade_status.py`
- `tests/test_screener.py`
- `tests/test_trade_simulation.py`
- `tests/test_walk_forward.py`

`python3 -m pytest`は47件通過。ただし、データ鮮度、部分取得失敗、通知分岐、通知先URL実値漏洩防止の専用テストは未確認です。

## 機密情報除外確認

- `.env`は読み込んでいません。
- 実際の通知先URL、認証値、個人認証情報は資料に含めていません。
- 通知コードは実値を含まないサニタイズ済み抜粋として記載しました。
- 生成後にユーザー指定の機密検査コマンドを実行します。
