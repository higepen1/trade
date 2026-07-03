# Notification Review Material

## 通知生成コード

実装: `run_easy_trend_daily_and_notify.py`

主要関数:

- `latest_data_status()` line 175: 最新データ日と期待日を比較。
- `read_outputs()` line 202: 最新日付の出力一式を読み込む。
- `lot_text()` line 274: 許容損失額から株数を逆算。
- `lot_plan()` line 284: 通常は-15%/+25%、Monsterは-20%/+30%。
- `classify_aggressive()` line 298: Aggressive Buy / Watch / Monsterなどに分類。
- `buy_judgement()` line 316: 買い候補、監視、買わないを判定。
- `make_report()` line 463: 詳細レポートとJSON payloadを生成。
- `build_slack_summary()` line 792: Slack向け短文を生成。
- `error_report()` line 888: エラー通知を生成。

サニタイズ済み抜粋:

```python
def lot_text(close, max_loss, stop_pct):
    risk_per_share = close * stop_pct
    shares = floor(max_loss / risk_per_share)
    return f"{shares}株(最大損失逆算)"

def lot_plan(row, monster=False):
    stop = 0.20 if monster else 0.15
    take = 0.30 if monster else 0.25
    return {
        "stop_line": close * (1 - stop),
        "take_profit_line": close * (1 + take),
        "lot_10k": lot_text(close, 10000, stop),
        "lot_20k": lot_text(close, 20000, stop),
        "lot_30k": lot_text(close, 30000, stop),
    }
```

実際の通知先URLや認証値はこの資料に含めていません。

## 通知本文の例

参照: `output/daily_slack_report_2026-07-02.md`

### 候補なしの場合

2026-07-02の詳細レポートでは以下でした。

- 最新日: 2026-07-02
- 最新日データ件数: 1987
- Buy件数: 0
- Monster件数: 0
- Watch件数: 0
- 今日買ってよい銘柄: なし
- 今日の行動: ノートレ

短文通知は、結論、市場、強いテーマ、本命監視、理由、詳細レポートパスを含みます。

### 候補ありの場合

候補ありの場合は`buy_candidate_block()`が最大3銘柄まで表示します。

含まれる項目:

- 銘柄コード/短縮名
- 分類
- Trend/Theme/Timing/Risk
- PF/Expectancy
- 現在値
- 損切り
- 利確
- 1万円/2万円/3万円の株数

### データ異常の場合

`main()`でデータが古い、出力ファイル不足、保存失敗などが起きると`error_report()`に分岐します。

表示項目:

- `Easy Trend ERROR`
- 日付
- 失敗ステップ
- 例外種別と内容
- 既存データ保護・手動確認の指示
- ログパス

### 実行日とデータ最新日が異なる場合

`slack_title()`は実行日とデータ日が違う場合、タイトルに「実行日」と「データ日」を併記します。ただし現在の`expected_latest_data_date()`は前市場営業日を期待するため、平日夜の運用で「当日データ」を期待するか「前営業日データ」を期待するかは仕様確認が必要です。

## 通知に含まれる項目

- 今日の行動: 買う / 監視 / ノートレ
- データ日
- 買い候補数、Monster数、Watch数
- 市場の強弱
- 強いテーマ
- 半導体/メモリの状態
- 今日買える銘柄
- 本命監視
- 市場上昇/下落、陽線/陰線
- 理由
- 詳細レポート

## 不足していそうな項目

- データ期待日と最新日を通常通知にも常時表示すること。
- データ取得成功率、最新日銘柄数の閾値判定結果。
- 祝日カレンダーの判定根拠。
- 「候補なし」と「データ異常」をSlackタイトルでさらに強く区別すること。
- Aggressiveレポート側のロットとSlack側のロットの前提差。

## 誤解を生む可能性がある表現

- 「今日の行動：買う」は、人間のTradingView確認前に買ってよいと誤解される可能性があります。
- 「対象外」が監視上位に並ぶと、買ってよい銘柄との違いが弱く見える可能性があります。
- Monster分類は`classify_aggressive()`の判定順により表示されない可能性があります。

## 人間が次に何をすべきか

現在の通知は、候補なしの日はノートレが明確です。候補ありの日はロットと損切り/利確が出ますが、TradingViewでAGG BUY、DANGERなし、25日線乖離、高値押し率、MA EXITを確認する手順を短文通知にも明示すると誤発注防止に有効です。
