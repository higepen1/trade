# Test And Quality Check

## pytest結果

実行コマンド:

```bash
python3 -m pytest
```

結果:

```text
collected 47 items
47 passed in 0.27s
```

実行環境:

- Python 3.11.8
- pytest 7.4.3
- 実行日: 2026-07-02

## テスト一覧

- `tests/test_backtest.py`: バックテストのしきい値、ランキングサマリー、未来データでスコアが変わらないこと、CSV/レポート出力。
- `tests/test_compare_trade_patterns.py`: 指定パターンの比較出力。
- `tests/test_entry_backtest.py`: セットアップ後のブレイクでエントリー、未ブレイク除外、未来データで候補スコアが変わらないこと、出力。
- `tests/test_fetch_yfinance_jp.py`: 日本株コード正規化、コード重複排除、CSV/エラー出力、取得フォールバック、リトライ、既存行再開、重複排除、旧エラーCSV読み込み。
- `tests/test_paper_trade_log.py`: CSV作成、1行追加、重複防止、更新、自動損切り/PnL計算、空値保存。
- `tests/test_paper_trade_status.py`: 最新行抽出、監視中抽出、利確/損切り/期限アラート、Markdown出力。
- `tests/test_screener.py`: ランク境界、流動性ウォッチリスト、ガードレール文言、長期下落除外、スコア内訳/TradingViewコード出力。
- `tests/test_trade_simulation.py`: 複数ランク解析、利確/損切り/同日両方ヒット時の扱い、期限退出、候補フィルタ、未来データでスコアが変わらないこと、出力。
- `tests/test_walk_forward.py`: 日付生成、複数as-of集計、未来データで初回スナップショットが変わらないこと、履歴不足日の扱い、出力。

## 検証されていること

- 一部のルックアヘッド防止。
- yfinance取得系のフォールバックと再開。
- 基礎スクリーナー、バックテスト、紙トレードの入出力。
- レポート出力の最低限の形。

## まだ検証されていないこと

- `build_top2000_universe.py`の部分取得失敗時フォールバック。
- `MIN_ACCEPTABLE_UNIVERSE`と`MIN_ACCEPTABLE_LATEST_ROWS`の安全弁。
- `run_easy_trend_daily_and_notify.py`のデータ鮮度チェック。
- `expected_latest_data_date()`の祝日/土日/年末年始。
- `latest_data_status()`が古いデータをstale判定すること。
- 通常通知、ノートレ通知、データ異常通知の分岐。
- Slack向け短文にロット、損切り、利確が正しく入ること。
- 通知先URLや認証値がMarkdown/JSON/logに漏れないこと。
- Aggressive Buy、Monster、Watchの境界条件。
- ETF、special_watch、avoid、Risk Avoidの除外がAggressiveと通知まで一貫すること。
- Aggressiveレポート側ロットとSlack通知側ロットの前提整合。

## データ鮮度テスト案

- 最新日が期待日より古い場合、`main()`が通常通知を作らずエラー通知に分岐する。
- 最新日が期待日と同じ場合、通常通知に進む。
- 実行日が月曜の場合、期待日は前週金曜になる。
- 祝日明け、年始、年末で期待日が正しく戻る。
- `jpholiday`未導入時の挙動を明示する。

## 部分取得失敗テスト案

- 取得成功ユニバースが1600未満、既存処理済み銘柄が1600以上なら既存保護。
- 増分更新で最新日が進み、最新日銘柄数1600以上なら採用。
- 増分更新で最新日銘柄数1600未満なら採用しない。
- `partial_fetch_universe=332`相当のケースで通常通知を止める。

## 通知分岐テスト案

- 買い候補あり: ロット、損切り、利確、分類が含まれる。
- 候補なし: ノートレであり、データ異常ではないことが明確。
- データ異常: `Easy Trend ERROR`になり、通常の「今日の行動：ノートレ」と混同しない。
- 実行日とデータ日が異なる場合、タイトルにデータ日が入る。

## 漏洩チェック

この資料作成後、以下の正規表現で`claude_review_pack/`を確認します。

```bash
grep -RniE "(通知先URL|認証値|実URL|実トークン)" claude_review_pack || true
```

ユーザー指定の検査コマンドも実行します。実値が見つかった場合は`[REDACTED]`に置換します。

## Claudeへの質問

- 現在の47件のテストで、実運用リスクに対して足りない最重要テストは何か。
- データ鮮度チェックはユニットテスト、結合テスト、疑似日付テストのどれで担保すべきか。
- Slack通知文の回帰テストはスナップショット形式がよいか、項目単位のアサーションがよいか。
- 過去期待値分析のルックアヘッド防止をどうテストすべきか。
