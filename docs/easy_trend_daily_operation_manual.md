# Easy Trend Bot v2 日次運用手順書

## 1. 目的

この手順書は、日本株Top2000を対象に、Easy Trend Bot v2 / Trend Aggressive Modeを使って、銘柄選定からTradingView確認、ロット計算、売買判断までを行うための運用手順をまとめたものです。

この戦略は、毎日売買するためのものではありません。
強いテーマ、強いトレンド、過去類似期待値、タイミングが揃った銘柄だけを狙います。

## 2. 全体の流れ

基本フローは以下です。

1. 日足データを更新する
2. Easy Trend Botの日次評価を実行する
3. 過去類似期待値を計算する
4. Trend Aggressive候補を確認する
5. 候補銘柄をTradingViewで確認する
6. 買う場合は最大損失額から株数を逆算する
7. Trend Risk 15またはMA Trend Holdで管理する
8. フォワード実績とEarned Risk Tierを確認する

## 3. 日次実行コマンド

### 3.0 事前準備(必須)

実行環境に`requirements.txt`のパッケージを導入しておきます。特に`jpholiday`は必須です。
未導入だと日本の祝日が営業日扱いになり、データ鮮度チェックが祝日のたびに偽の「データ異常」通知を出します。

```bash
# launchdが使うpyenv環境(必須)
/Users/hanamizuki/.pyenv/versions/3.11.8/bin/python3 -m pip install -r requirements.txt
# 手動実行に使う環境
python3 -m pip install -r requirements.txt
# 確認
python3 -c "import jpholiday; print('jpholiday OK')"
```

データ確定判定時刻を変えたい場合は環境変数`EASY_TREND_DATA_READY_HOUR_JST`を設定します(launchd経由は`run_easy_trend_daily.sh`が18を設定)。
時刻判定はマシンのローカル時計ではなくJST(Asia/Tokyo)基準です。

日次のデータ更新は既存Top2000の増分更新が優先され、全銘柄フル再構築(ユニバース入替)は週1回だけ自動で試行されます。
即時にユニバースを入れ替えたい場合は`python3 build_top2000_universe.py --full-rebuild`を手動実行してください。
launchdの実行時刻は平日18:30です(17:00はyfinanceのレートリミット/反映余裕の問題があったため変更)。

### 3.1 データ更新

まず、最新の日足データを更新します。

```bash
python3 build_top2000_universe.py
```

成功終了時は`data/universe_snapshots/top2000_universe_YYYY-MM-DD.csv.gz`にも当日のユニバースが保存されます。

### 3.2 日次評価レポート作成

```bash
python3 generate_today_easy_trend_evaluation.py
```

主な出力:

```text
output/today_easy_trend_evaluation_YYYY-MM-DD.md
output/today_easy_trend_evaluation_YYYY-MM-DD.csv
output/easy_trend_theme_ranking_YYYY-MM-DD.md
```

ここでは、各銘柄のTrend Grade、Easy Grade、Timing Grade、Theme Grade、Risk Grade、Final Gradeを確認します。

### 3.3 過去類似期待値の計算

```bash
python3 analyze_easy_trend_historical_expectancy.py
```

主な出力:

```text
output/easy_trend_historical_expectancy_YYYY-MM-DD.md
output/easy_trend_historical_expectancy_YYYY-MM-DD.csv
```

ここでは、現在の銘柄状態が過去の類似局面と比べてどれくらい期待値があるかを確認します。

確認する主な項目:

- PF
- +10%到達率
- 20日平均リターン
- 40日平均リターン
- -8%到達率
- 類似件数
- Expectancy Grade

### 3.4 Aggressive候補の確認

```bash
python3 generate_today_easy_trend_aggressive.py
```

主な出力:

```text
output/today_easy_trend_aggressive_YYYY-MM-DD.md
output/today_easy_trend_aggressive_YYYY-MM-DD.csv
output/easy_trend_aggressive_rule.md
```

日次で最優先で見るファイルはこれです。

```text
output/today_easy_trend_aggressive_YYYY-MM-DD.md
```

Slack通知には以下も表示されます。

- `🌐 市場`: TOPIX/日経の25日線上/下と25日線傾き。候補の昇格・降格には使いません。
- `📈 フォワード実績`: 通知終値ベースの仮想実績。クローズ10件未満は蓄積中表示です。
- `🎚️ リスクTier`: フォワード実績から機械判定された現在の最大損失額Tier。

## 4. 日次で見る順番

### 4.1 最優先: Aggressiveレポート

最初に見るのは以下です。

```text
output/today_easy_trend_aggressive_YYYY-MM-DD.md
```

見る項目:

- Aggressive Buy Candidate
- Monster Trend Candidate
- Aggressive Watch

判断基準:

- Aggressive Buy Candidate: 実弾検討
- Monster Trend Candidate: 本命限定で実弾検討
- Aggressive Watch: 監視。すぐには買わない
- 候補なし: 新規買いなし

### 4.2 次に過去類似期待値を見る

対象銘柄について以下を確認します。

- PF 2.0以上
- +10%到達率 60%以上
- 20日平均リターン +5%以上
- Expectancy Grade B以上

この戦略では、-8%到達率が高いだけではNGにしません。
強トレンド銘柄は一度深く沈んだ後に復活するケースが多いため、PF、+10%到達率、平均リターンを優先します。

### 4.3 テーマランキングを見る

確認ファイル:

```text
output/easy_trend_theme_ranking_YYYY-MM-DD.md
```

見る項目:

- 今日一番強いテーマ
- 今日一番期待値が高いテーマ
- テーマ内の上位銘柄

優先テーマ例:

- 半導体
- メモリ
- AI
- データセンター
- 電線
- 電力インフラ
- ロボット
- 防衛
- 宇宙
- 銅

テーマが強く、個別株もAggressive候補に出ている場合、信頼度が上がります。

## 5. TradingView確認手順

### 5.1 チャート設定

TradingViewでは日足を使います。

- 時間足: 日足
- 補助確認: 週足
- 短期足: 基本不要

### 5.2 インジケーター設定

Easy Trend Aggressive Mode v2インジケーターを表示します。

Codex候補銘柄を見る場合は、インジケーター設定で以下をONにします。

- Codex候補だけをシグナル対象にする: ON
- この銘柄はCodex Aggressive候補: ON

Monster候補の場合だけ、さらに以下をONにします。

- この銘柄はMonster候補: ON

### 5.3 TradingViewで見る判定

- AGG BUY: 買い検討
- WATCH: 監視
- DANGER: 買わない
- MA EXIT: 保有中なら撤退候補

買い検討できるのは、原則としてAGG BUYが出た場合です。

WATCHは、銘柄は良いがタイミング待ちです。
DANGERは買いません。

## 6. 買い判断

### 6.1 買ってよい条件

以下が揃った場合のみ、実弾を検討します。

- CodexでAggressive Buy Candidate または Monster Trend Candidate
- TradingViewでAGG BUY
- DANGERが出ていない
- 25日線乖離が大きすぎない
- 過去類似期待値が良い
- 最大損失額から株数を逆算できる

### 6.2 Aggressive Watchの場合

Aggressive Watchはすぐ買いません。

以下を待ちます。

- DANGERが消える
- 陽線が出る
- 前日高値を抜く
- WATCHからAGG BUYへ変化する
- 25日線との距離が詰まる

### 6.3 買わない条件

以下の場合は買いません。

- DANGERが出ている
- Final Grade D/X
- avoid
- special_watch
- インバースETF
- レバETF本体
- テーマも期待値も弱い
- 25日線乖離が大きすぎる
- Aggressive Watchのまま反発確認がない

## 7. ロット計算

100株固定は禁止です。
必ず最大損失額から株数を逆算します。

### 7.1 基本ロット

リスクTierに応じて最大損失額が変わります。Tierは`data/forward_tracking/forward_log.csv`のクローズ済みフォワード実績だけから自動判定され、手動昇格はしません。

| Tier | 条件 | 通常 | 本命 | Monster |
|---|---|---:|---:|---:|
| 0 | 初期。クローズ20件未満は常にここ | 1万円 | 2万円 | 3万円 |
| 1 | クローズ20件以上かつ全期間PF 1.5以上 | 2万円 | 4万円 | 5万円 |
| 2 | クローズ40件以上かつ全期間PF 2.0以上 | 3万円 | 6万円 | 8万円 |

直近20件PFが1.0未満、または直近の連敗が5以上なら、昇格条件を満たしていても1ティア降格します。

### 7.2 Trend Risk 15の計算

Trend Risk 15では、損切りは-15%です。

```text
株数 = 許容損失額 ÷ （買値 × 15%）
```

例:

```text
買値: 92,000円
1株あたりリスク: 92,000円 × 15% = 13,800円
```

この場合:

- 最大損失1万円: 1株でもややオーバー
- 最大損失2万円: 1株
- 最大損失3万円: 2株

## 8. 保有後の管理

### 8.1 主力出口: Trend Risk 15

- 損切り: -15%
- 利確: +25%
- 最大保有: 60営業日

### 8.2 補助出口: MA Trend Hold

- 初期損切り: -15%
- 25日線を2日連続で終値割れたら撤退候補
- 高値から-15%下落で撤退候補
- 最大保有: 80営業日

### 8.3 Monster Trend

Monster候補のみ使います。

- 損切り: -20%
- 利確: +30%
- 最大保有: 80営業日

## 8.4 フォワード実績の確認

日次通知後に`track_easy_trend_forward.py`が実行され、通知候補の仮想成績を更新します。

```bash
python3 track_easy_trend_forward.py
```

主な出力:

```text
data/forward_tracking/forward_log.csv
output/forward_tracking_summary_YYYY-MM-DD.md
```

これは通知終値ベースの仮想トラッキングであり、実際の約定とは異なります。トラッキングが失敗しても通常通知・データ鮮度ゲートは止めず、次回Slack通知に`⚠️ トラッキング失敗`が出ます。

## 9. 判断例

### 9.1 キオクシアの例

- Codex: Aggressive A / Watch
- 過去期待値: PF2.91、+10率75%、20日平均+14%
- TradingView: DANGER
- 25日線乖離あり
- 判断: 買わない。押し目・再加速待ち

結論:

- 銘柄は良い
- 期待値もある
- ただしタイミングが悪い
- よって待ち

## 10. 最終ルール

- Codexで戦場と候補を選ぶ
- TradingViewでタイミングを見る
- ロットは最大損失から逆算する
- DANGERでは買わない
- AGG BUYだけ実弾検討
- 100株固定は禁止

## 11. 週次バックアップ(週1回、任意の日)

フォワードログはTier判定の唯一の根拠であり再生成できないため、週1回コミット・pushします。

```bash
cd /Users/hanamizuki/Projects/trade
git add data/forward_tracking/forward_log.csv
git commit -m "forward_log weekly backup"
git push
```

コード変更をした週は、コード変更のコミットと分けてコミットしてください。
