# Code Map

## データ取得・更新

- `build_top2000_universe.py`: JPX上場銘柄一覧を取得し、yfinanceで日足を取得。売買代金上位Top2000を作成し、`data/processed/top2000_daily/top2000_daily.csv`を更新する。
- 入力: JPX listed issues、yfinance、既存`data/top2000_universe.csv`、既存処理済み日足。
- 出力: `data/top2000_universe.csv`、`data/raw/top2000_daily/*.csv`、`data/processed/top2000_daily/top2000_daily.csv`、`data/processed/top2000_daily/top2000_errors.csv`、`output/top2000_universe_build_report.md`。

## ユニバース作成

- `build_top2000_universe.py`: 直近60営業日平均売買代金でTop2000を構築。
- 部分取得失敗時は、既存Top2000を短期間増分更新するフォールバックを試す。最新日銘柄数が1600未満なら採用しない。

## 評価・スコアリング

- `easy_trend_lib.py`: 特徴量、テーマ検出、ETF/special_watch判定、基礎スコア、ロット補助、バックテスト共通関数。
- `generate_today_easy_trend_evaluation.py`: 最新日のTrend/Easy/Timing/Theme/Risk/Final/Expectancyを統合し、日次評価とテーマランキングを出力。

## 過去期待値分析

- `analyze_easy_trend_historical_expectancy.py`: 過去類似局面を抽出し、20日/40日リターン、PF、+10%到達率、-8%到達率、MFE/MAEを計算。
- 入力: `data/processed/top2000_daily/top2000_daily.csv`
- 出力: `output/easy_trend_historical_expectancy_YYYY-MM-DD.csv/md`

## Aggressive候補生成

- `generate_today_easy_trend_aggressive.py`: 日次評価にAggressive Grade/Actionを付与し、買い候補・監視候補を出力。
- 入力: `output/today_easy_trend_evaluation_YYYY-MM-DD.csv`
- 出力: `output/today_easy_trend_aggressive_YYYY-MM-DD.csv/md`、`output/easy_trend_aggressive_rule.md`

## 通知生成

- `run_easy_trend_daily_and_notify.py`: 日次処理のオーケストレーション、データ鮮度確認、Slack向け本文生成、レポート保存、通知送信。
- 出力: `output/daily_slack_report_YYYY-MM-DD.md/json`、`logs/easy_trend_daily.log`

## 日次オーケストレーション

`run_easy_trend_daily_and_notify.py`の実行順:

1. `build_top2000_universe.py`
2. `generate_today_easy_trend_evaluation.py`
3. `analyze_easy_trend_historical_expectancy.py`
4. `generate_today_easy_trend_evaluation.py`
5. `generate_today_easy_trend_aggressive.py`
6. データ鮮度確認
7. レポート生成
8. Slack通知

## Slack通知までの流れ

`read_outputs()`が最新日付の評価・Aggressive・期待値・テーマ出力を読み、`merge_frames()`で統合します。`make_report()`が詳細Markdown/JSONを作り、`build_slack_summary()`がモバイル向け短文を作ります。異常時は`error_report()`を送ります。

## テスト

現在のpytest対象は以下です。

- `tests/test_backtest.py`
- `tests/test_compare_trade_patterns.py`
- `tests/test_entry_backtest.py`
- `tests/test_fetch_yfinance_jp.py`
- `tests/test_paper_trade_log.py`
- `tests/test_paper_trade_status.py`
- `tests/test_screener.py`
- `tests/test_trade_simulation.py`
- `tests/test_walk_forward.py`

2026-07-02時点で`python3 -m pytest`は47件通過。ただし、データ鮮度チェック、部分取得失敗フォールバック、Slack通知分岐の専用テストは見当たりませんでした。

## 設定・ログ・launchd

- `scripts/run_easy_trend_daily.sh`: 実行ラッパー。`.env`を読み込み、`run_easy_trend_daily_and_notify.py`を実行。
- `docs/com.easytrend.daily.plist.example`: 平日17:00にlaunchd実行する例。
- `logs/easy_trend_daily.log`: 日次実行ログ。
- `logs/easy_trend_daily.err.log`: launchd stderr。旧パス参照のエラー履歴あり。
