# Easy Trend Bot v2 / Trend Aggressive Mode 仕様書

最終更新: 2026-07-03
対象コードベース: `/Users/hanamizuki/Projects/trade`

---

## 1. 目的と位置づけ

日本株Top2000の日足データから「今もっとも簡単に上昇トレンドへ乗れそうな銘柄」を抽出し、Slackへ日次通知する**人間の判断補助ツール**。

- **自動発注機能はない。今後も追加しない。**
- 通知された買い候補は、人間がTradingViewで最終確認(AGG BUY表示・DANGERなし等)してから判断する。
- 毎日売買するBOTではない。候補なしの日はノートレを許容する。
- ロットは100株固定禁止。最大損失額から株数を逆算する。

### 1.1 優先順位(戦略思想)

銘柄選定 > テーマ・資金流入 > トレンドの強さ > 簡単さ > タイミング > ロット管理 > テクニカル。

### 1.2 対象・時間軸

| 項目 | 値 |
|---|---|
| 対象 | 日本株Top2000(直近60営業日平均売買代金上位) |
| 足種 | 日足(yfinance、未調整価格) |
| 想定保有 | 20〜80営業日(主力最大60、Monster最大80) |
| 対象外 | レンジ銘柄、弱い反発、薄商い、テーマ性なし、低ボラ優待株、インバースETF、レバETF本体、special_watch(バイオ/赤字材料株)、avoid |

---

## 2. システム構成

### 2.1 日次パイプライン

`run_easy_trend_daily_and_notify.py` が以下を順に実行する(launchdから平日18:30 JSTに起動)。

1. `build_top2000_universe.py` — 日足データ更新
2. `generate_today_easy_trend_evaluation.py` — 日次評価(Grade付与)
3. `analyze_easy_trend_historical_expectancy.py` — 過去類似期待値
4. `generate_today_easy_trend_evaluation.py`(再実行) — 期待値を評価へマージ
5. `generate_today_easy_trend_aggressive.py` — Aggressive候補生成
6. データ鮮度チェック(ゲート)
7. 日次レポート生成・保存(`output/daily_slack_report_YYYY-MM-DD.md/json`)
8. Slack通知(短文)
9. フォワードトラッキング更新(`track_easy_trend_forward.py`)。失敗しても通常通知・鮮度ゲートは妨げず、次回通知に警告を出す。

いずれかのステップ失敗、または鮮度ゲート不合格の場合は、通常通知の代わりに**エラー通知**(§7.5)を送る。

### 2.2 主要ファイル

| ファイル | 役割 |
|---|---|
| `easy_trend_lib.py` | 特徴量、テーマ検出、ETF/special_watch判定、スコア、`GRADE_RANK`、`fixed_stop_lot`、分割検知、バックテスト共通関数 |
| `build_top2000_universe.py` | JPX銘柄一覧+yfinanceで日足構築。増分優先・週次フル再構築・安全弁 |
| `generate_today_easy_trend_evaluation.py` | Trend/Easy/Timing/Theme/Risk/Final Grade、テーマランキング |
| `analyze_easy_trend_historical_expectancy.py` | 過去類似局面の期待値(PF、+10%到達率等)とExpectancy Grade |
| `generate_today_easy_trend_aggressive.py` | Aggressive Grade/Action(買い候補・Monster判定の正) |
| `run_easy_trend_daily_and_notify.py` | オーケストレーション、鮮度ゲート、レポート、Slack通知 |
| `track_easy_trend_forward.py` | 通知候補の前向き仮想実績を記録・集計 |
| `validate_easy_trend_aggressive_exit.py` | 出口ルール別バックテスト(検証用、日次実行外) |
| `scripts/run_easy_trend_daily.sh` | launchd用ラッパー(.env読込、`EASY_TREND_DATA_READY_HOUR_JST=18`設定) |

### 2.3 主要データ・出力

| パス | 内容 |
|---|---|
| `data/top2000_universe.csv` | Top2000ユニバース(コード・売買代金順位) |
| `data/universe_snapshots/top2000_universe_YYYY-MM-DD.csv.gz` | 成功更新日のユニバーススナップショット |
| `data/forward_tracking/forward_log.csv` | 通知候補のフォワード仮想実績 |
| `data/processed/top2000_daily/top2000_daily.csv` | 全銘柄統合日足(date, code, name, OHLCV, market) |
| `data/processed/top2000_daily/last_full_rebuild_attempt.txt` | フル再構築の最終試行日マーカー |
| `data/raw/top2000_daily/*.csv` | 銘柄別raw日足 |
| `output/today_easy_trend_evaluation_YYYY-MM-DD.csv/md` | 日次評価 |
| `output/easy_trend_historical_expectancy_YYYY-MM-DD.csv/md` | 期待値 |
| `output/today_easy_trend_aggressive_YYYY-MM-DD.csv/md` | Aggressive候補 |
| `output/daily_slack_report_YYYY-MM-DD.md/json` | 日次レポート(詳細/機械可読、`market_regime`/`risk_tier`含む) |
| `output/forward_tracking_summary_YYYY-MM-DD.md` | フォワード実績集計 |
| `logs/easy_trend_daily.log` | 日次実行ログ |

---

## 3. データ層(build_top2000_universe.py)

### 3.1 取得経路(増分優先)

日次のデフォルトは**増分更新**: 既存Top2000(2000銘柄)の直近約10日分のみ取得し、既存CSVへマージする。全銘柄フル再構築(約4250銘柄×5年 — ユニバース入替を伴う)は`last_full_rebuild_attempt.txt`から**7日以上経過した場合のみ**自動試行する(`--full-rebuild`で強制可)。毎日のフル再構築連射がyfinanceのレートリミットを踏み、部分取得失敗の主因だったため(2026-07-03インシデント)。

```
should_full_rebuild() ?
 ├─ No → 増分更新 → 成功: 終了(incremental_first=1)
 │                → 失敗: フル再構築へフォールバック
 └─ Yes → フル再構築
          ├─ 健全(ユニバース≥1600 かつ 最新日行数≥1600) → 全量書き込み
          └─ 部分失敗 → 増分更新を試行 → 成功: 採用 / 失敗: 既存データ保持(kept_existing=1)
```

### 3.2 レートリミット対策

- バッチ(既定80銘柄)の欠け率が**50%超**の場合のみスロットリングとみなし、20秒待って欠け分だけ最大2回再取得。少数欠け(上場廃止等)ではリトライしない。
- バッチ間に1秒のディレイ。

### 3.3 安全弁

| 定数 | 値 | 意味 |
|---|---|---|
| `MIN_ACCEPTABLE_UNIVERSE` | 1600 | フル再構築の取得ユニバースがこれ未満なら不採用 |
| `MIN_ACCEPTABLE_LATEST_ROWS` | 1600 | 最新日の銘柄数がこれ未満なら不採用(フル/増分共通) |
| 増分の最新日 | 前回最新日より進んでいること | 進んでいなければ不採用 |

不採用時は既存processed CSVを**上書きしない**。増分更新時のraw CSVは既存とマージして書くため履歴を破壊しない。

### 3.4 ログマーカー(stdout)

`incremental_first` / `incremental_first_failed` / `partial_fetch_universe` / `full_rebuild_success_count` / `full_rebuild_latest_rows` / `latest_rows` / `kept_existing` / `incremental_update` / `raw_preserved` / `raw_merged`

### 3.5 価格の注意

`auto_adjust=False`(未調整価格)+`repair=True`。分割・併合は§4.4の検知でデータ品質側から除外する。

### 3.6 ユニバース日次スナップショット

データ更新が成功終了した場合、当日の`data/top2000_universe.csv`を`data/universe_snapshots/top2000_universe_YYYY-MM-DD.csv.gz`へ保存する。`snapshot_date`列を付与し、同日再実行は上書きする。部分取得保持・失敗終了時はスナップショットを作らない。

---

## 4. 評価層(特徴量とGrade)

### 4.1 特徴量(easy_trend_lib.add_features)

移動平均(25/75日)と乖離・傾き、20/60日/年初来ブレイク、ret1/5/20/60、出来高・売買代金比率、陽線率、上昇日率、押し目率、高値安値切り上げ、上ヒゲ、ギャップ、レンジ判定、TOPIX/日経相対、価格調整異常、等。

### 4.2 Grade定義(generate_today_easy_trend_evaluation.py)

| Grade | 判定概要 |
|---|---|
| **Trend** | 20日/60日/年初来高値更新、25/75日線上、20日リターン≥15%、60日≥30%、TOPIX比20日≥+8%を加点。9点S / 7点A / 5点B / 3点C |
| **Easy** | 25日線上率≥85%、陽線率≥55%、上昇日率≥55%、平均回復日数≤2.5、高値/安値切り上げ、+3%到達≤4日、20日DD≥-10%を加点。8点S / 6点A / 4点B / 2点C |
| **Timing** | 除外/レンジ=D。レバETF/special/テーマETF=C。乖離≥25%・5日≥+30%・20日≥+80%=C。20日高値から-3〜-12%押し+25日線上=S。25日線上+5日<+15%=A。他=B |
| **Theme** | 半導体/AI/メモリ/電線/データセンター: theme_score≥8でS、他A。電力インフラ/ロボット/防衛/宇宙/銅=A。他テーマあり=B。なし=D |
| **Risk** | インバースETF/価格調整異常/**分割taint期間**=Avoid。レバETF/special_watch/avoid、乖離≥25%、20日≥+80%=High。終値安値寄り、上ヒゲ≥4%、売買代金20日平均<1億円=Medium。他=Low |
| **Final** | S=実弾候補 / A=押し目・再加速待ち / B=監視 / C=強いが難しい / D=触らない / X=除外 |

### 4.3 Gradeの並び順(共通ルール)

**Gradeを文字列のままソートしてはならない。** 必ず`easy_trend_lib.GRADE_RANK`(S:0 < A:1 < B:2 < C:3 < D:4 < X:5)/`grade_sort_key()`で数値化してソートする。

### 4.4 株式分割・価格調整の検知

- 検知条件: `high/prev_close ≥ 1.5` または `low/prev_close ≤ 0.55`(2:1分割・3:1分割・併合を捕捉。TSEの値幅制限上、正常な1日でこの比率にはならない)。
- `split_taint`: 検知イベントの**前85営業日〜後75営業日**を汚染期間としてマーク(未来リターン最大80日・MA75の汚染範囲)。
- 効果: 当日候補はRisk Avoid(=Aggressive除外)、期待値プール・出口検証からも除外。
- ログ: `price_adjustment_anomaly_days` / `anomaly_codes` / `split_taint_today` / `expectancy_pool_split_taint_excluded` / `exit_validation_split_taint_excluded`。

---

## 5. 期待値層(analyze_easy_trend_historical_expectancy.py)

### 5.1 計算方法

最新日の対象銘柄(FOCUS銘柄、Final S/A/B/C、主要テーマ、score≥45の上位350)に対し、過去5年(2021-06以降)の類似局面を検索する。

- 類似度: easy_trend_score差、Trend/Easy/Risk Grade差、Timing一致、v2_action一致、ret5/20/60、出来高/売買代金比率、25日線乖離、20日高値押し率、テーマ一致(+6)。
- **自銘柄はプールから除外**(自分の直近の過去にマッチして「最近上がっている」の言い換えになるのを防ぐ)。
- **同一銘柄の近接日(28暦日≒20営業日以内)は最類似の1件にデデュープ**。
- 類似度60以上・最大200件を採用。未来リターンは5/10/20/40営業日、MFE/MAEは20営業日(shiftベース、ルックアヘッドなし)。

### 5.2 Expectancy Grade

| Grade | 条件 |
|---|---|
| X | 類似件数<10 |
| S | ≥20件、PF≥2.5、+10%到達≥60%、-8%到達<35% |
| A | ≥15件、PF≥2.0、+10%≥50%、-8%<45% |
| B | ≥10件、PF≥1.3、20日平均>0 |
| C | ≥10件、0.8≤PF<1.3 |
| D | それ以外 |

### 5.3 位置づけ(重要)

**Expectancy Gradeは買い根拠ではなく参考情報。** 母集団が「現在のTop2000構成」であるため生存者バイアス(look-ahead universe)を含み、数値は上振れ方向に偏る。この注意はレポート・Slack通知に常設される。ポイントインタイム検証(ユニバース日次スナップショット)はTODO。

---

## 6. Aggressive層(generate_today_easy_trend_aggressive.py)

### 6.1 基礎条件(base_conditions)

以下**すべて**を満たすこと:

- individual_stock(ETF類は不可)
- Risk Grade ≠ Avoid
- v2_actionがexcluded_inverse_etf / leveraged_etf_watch / special_watch / avoidでない
- Trend Grade S/A、Easy Grade S/A、Theme Grade S/A
- Expectancy Grade B以上
- PF(20日) ≥ 2.0、+10%到達率 ≥ 60%、20日平均リターン > +5%

### 6.2 Aggressive Grade

X=除外または基礎条件未達(ただしExpectancy B以上+Trend S/AはC)。基礎条件合格のうえで、Expectancy A以上+PF≥2.5++10%≥65%ならS、Expectancy B以上+PF≥2.0++10%≥60%ならA、Timing Cまたは乖離≥25%ならB。

### 6.3 Aggressive Action(候補分類の正)

| action | 条件 |
|---|---|
| `monster_buy_candidate` | 買い候補条件(下記)に加え、Trend S・Theme S・Expectancy A以上・PF≥2.5・+10%到達率≥65%。**基礎条件込みの買い候補の部分集合。条件不足の銘柄がMonsterになることはない** |
| `aggressive_buy_candidate` | Grade S/A かつ Timing S/A/B かつ 25日線乖離<25% |
| `aggressive_watch` | Grade S/A/Bだが買い位置ではない(過熱・乖離大) |
| `aggressive_no_trade` | 期待値はあるが条件不足 |
| `exclude` | 除外(Grade X) |

**買い候補の正はこのaction列。** 通知側・レポート側はこれを写像するだけで、独自の昇格ロジックを持たない。

---

## 7. 通知層(run_easy_trend_daily_and_notify.py)

### 7.1 時刻・日付の基準

すべて**JST(`ZoneInfo("Asia/Tokyo")`)基準**。マシンのローカル時計のタイムゾーンに依存しない。

### 7.2 データ鮮度チェック(通知前ゲート)

- 期待データ日: 当日が営業日かつ実行時刻が`EASY_TREND_DATA_READY_HOUR_JST`(launchd経由の既定18)以降なら**当日**。それ以前・休場日は直近の前営業日。
- 休場判定: 土日、12/31、1/1〜1/3、jpholidayによる祝日。**jpholidayは必須**(未導入だと祝日に偽のデータ異常通知が出る。未導入時はログ・通知本文に警告)。
- ゲート条件(いずれか該当で通常通知を作らずエラー通知):
  - `is_stale`: 最新データ日 < 期待データ日(**1営業日でも古ければ止まる**)
  - `rows_ok=False`: 最新日の銘柄数 < 1600(`MIN_NOTIFY_LATEST_ROWS`)
- 重要銘柄(285A、8035)の欠落は警告(ゲートではない)。
- 毎回ログに出力: `latest_data_date` / `expected_data_date` / `latest_rows` / `is_stale` / `rows_ok` / `missing_critical`。

### 7.3 買い判定(judgement)

- action ∈ {monster_buy_candidate, aggressive_buy_candidate} → 原則「買い候補」。ただし安全フィルタ(is_bad/長い上ヒゲ/Risk High・Avoid)に該当する場合は**降格のみ**(「買わない」)。昇格は一切しない。
- 降格が発生した場合、件数と銘柄・理由をレポートに明記し、Slackの理由欄に「安全フィルタ降格N件」を表示する。
- Buy/Monster/Watch件数はレポート・Slackともにaction基準で一致する。

### 7.4 ロット計算(fixed_stop_lot)

```
株数 = floor( 最大損失額 ÷ (買値 × 損切り率) )
```

- 損切り率は**出口ルールと完全一致**: 通常(Trend Risk 15)=15%、Monster(Trend Risk 20)=20%。
- 最大損失額: 1万円(通常) / 2万円(本命) / 3万円(Monster上限)。
- 1株でも最大損失額を超える場合は「**見送り(1株の想定損失N円が予算超過)**」と表示し、株数0とする。
- 単元未満株前提(表示に明記)。通知の株数は前日終値ベースのため、**寄り付き価格で再計算**が必須。
- Slack通知・Aggressiveレポート・出口検証で同一基準(株数一致をテストで担保)。

### 7.5 通知の3分岐

| 種別 | トリガー | 特徴 |
|---|---|---|
| 通常通知(候補あり) | ゲート合格+買い候補≥1 | 先頭`🟢 Easy Trend Daily | YYYY-MM-DD (曜)`。`📊 今日の判断: 買い候補あり(TV確認後に判断)`、市場レジーム、強テーマ、Monster/BUY候補、🛑損切、🎯利確、Tier別株数、**最終確認チェックリスト5項目**、期待値注意書き |
| 通常通知(ノートレ) | ゲート合格+買い候補0 | 先頭`⚪ Easy Trend Daily | YYYY-MM-DD (曜)`。「今日の判断:ノートレ」。市場レジーム・テーマ・監視銘柄 |
| エラー通知 | ゲート不合格・ステップ失敗 | 「🚨【Easy Trend ERROR / データ異常】」+「これは通常のノートレ通知ではありません。本日の新規買い判断は行わないでください。」+失敗ステップ・例外・ログパス |

共通の警告表示:

- 実行日≠データ最新日: 「⚠️ 注意:実行日とデータ最新日が異なります。新規買いは慎重判断。」
- jpholiday未導入: 「⚠️ jpholiday未導入のため、日本の祝日判定が不完全です。…」

最終確認チェックリスト(買い候補ブロック直下に常設):

1. TradingViewでAGG BUY表示
2. DANGERなし
3. 25日線乖離が過熱しすぎていない
4. 寄り付き価格で株数を再計算
5. 決算・材料・出来高を確認

### 7.6 市場レジーム表示

`easy_trend_lib.market_regime()`でTOPIX・日経それぞれの終値が25日線の上/下か、25日線傾きが上向き/下向きかを表示する。候補の昇格・降格には使わない。両指数とも25日線下の場合は「市場レジーム弱含み。新規買いは特に慎重に。」を通知・レポートへ出す。

### 7.7 フォワードトラッキング

`track_easy_trend_forward.py`は、日次通知後に`daily_slack_report_YYYY-MM-DD.json`の安全フィルタ後買い候補を`data/forward_tracking/forward_log.csv`へ記録する。open中の同一銘柄は重複追記しない。

open行は最新日足で仮想クローズする。安値がstop以下ならstop、 高値がtarget以上ならtarget、最大保有(通常60営業日/Monster80営業日)到達ならtimeで終値クローズする。ギャップ時は始値をexit_priceに使う。split_taint等のデータ異常は`data_anomaly`でクローズし、集計から除外する。

集計は`output/forward_tracking_summary_YYYY-MM-DD.md`に保存し、Slackには`📈 フォワード実績`を1行だけ表示する。クローズ10件未満はPF/勝率を出さず「蓄積中」とする。これは通知終値ベースの仮想トラッキングであり、実際の約定とは異なる。

### 7.8 Earned Riskティア

リスク拡大はフォワード実績でのみ段階解禁する。手動昇格用の環境変数・CLIフラグはない。

| Tier | 条件 | 通常 | 本命 | Monster |
|---|---|---:|---:|---:|
| 0 | 無条件。クローズ20件未満は常にここ | 1万円 | 2万円 | 3万円 |
| 1 | クローズ≥20件 かつ 全期間PF≥1.5 | 2万円 | 4万円 | 5万円 |
| 2 | クローズ≥40件 かつ 全期間PF≥2.0 | 3万円 | 6万円 | 8万円 |

降格は昇格より優先する。直近20件PF<1.0、または直近の連敗≥5なら即時に1ティア降格する。`fixed_stop_lot`の損切り率は通常15%/Monster20%のまま、最大損失額だけをTier表から参照する。

禁止文言: 「今日の行動:買う」等、確認前の購入を誘導する表現。監視バケットは「◎ 条件接近(監視)」と表記する。

### 7.6 CLIオプション

| フラグ | 意味 |
|---|---|
| `--skip-run` | 生成ステップを飛ばし既存出力で通知処理のみ |
| `--no-slack` | Slack送信せずレポート保存のみ |

---

## 8. 出口ルール(人間の運用ルール)

| ルール | 損切り | 利確 | 最大保有 | 備考 |
|---|---|---|---|---|
| Trend Risk 15(通常) | -15% | +25% | 60営業日 | ロットは15%基準 |
| MA Trend Hold | -15%初期 | なし(トレイル) | 80営業日 | 25日線2日連続終値割れ、高値-15%で撤退候補 |
| Trend Risk 20 Monster | -20% | +30% | 80営業日 | 検証9件のみ。当面は通常ロット推奨 |
| Exit A | — | +10%後建値撤退 | 30営業日 | 比較用 |

禁止事項: 100株固定、候補なし日の無理買い、DANGER買い、Watchの反発未確認買い、インバース/レバETF/special_watch/avoid買い、スコアの頻繁な調整。

---

## 9. 運用

### 9.1 スケジュール

- launchd `com.easytrend.daily`: **平日18:30 JST**(17:00からyfinanceレートリミット/反映余裕のため変更)。
- ラッパー: `scripts/run_easy_trend_daily.sh`(pyenv 3.11.8を使用、.env読込)。

### 9.2 環境変数

| 変数 | 既定 | 意味 |
|---|---|---|
| `SLACK_WEBHOOK_URL` | (未設定なら送信スキップ) | 通知先。**ログ・レポートに出力しない** |
| `EASY_TREND_DATA_READY_HOUR_JST` | コード既定17 / launchd経由18 | この時刻(JST)以降の営業日実行は当日データを期待 |

### 9.3 依存パッケージ

`requirements.txt`参照(pandas, yfinance, certifi, **jpholiday(必須)**, pytest)。launchd環境(pyenv 3.11.8)と手動実行環境の両方に導入すること。

### 9.4 手動操作

```bash
python3 build_top2000_universe.py                 # データ更新(増分優先)
python3 build_top2000_universe.py --full-rebuild  # ユニバース入替を強制
python3 run_easy_trend_daily_and_notify.py --skip-run --no-slack  # ドライラン
python3 validate_easy_trend_aggressive_exit.py    # 出口検証の再生成(重い)
python3 -m pytest                                 # テスト
```

詳細は`docs/easy_trend_daily_operation_manual.md`。

---

## 10. セキュリティ・機密

- Webhook URL・APIキー・トークン・認証情報をログ・レポート・出力に書かない。
- エラー通知には例外メッセージ先頭160字のみ(URLを含み得る詳細は載せない方針)。
- `.env`は実行時にのみ読み込む。ドキュメント・レビュー資料に実値を転記しない。
- 定期チェック: `grep -RniE "webhook|token|secret|api_key|apikey|password|xoxb|hooks.slack" output logs claude_review_pack`

---

## 11. テスト

`python3 -m pytest`(2026-07-03時点: 141 passed / 1 skipped)。

| ファイル | 対象 |
|---|---|
| `tests/test_easy_trend_freshness.py` | 期待データ日(17時境界・月曜・土日・年末年始・env上書き)、jpholiday有無、stale/行数ゲート、警告文 |
| `tests/test_easy_trend_main_gate.py` | main()のE2E: stale/行数不足でエラー通知・通常レポート非生成・exit 1 |
| `tests/test_easy_trend_actions_and_lots.py` | Monster基礎条件必須、昇格禁止、Tier別ロット、Earned Risk境界/降格、Slack=レポート株数一致、Gradeソート |
| `tests/test_easy_trend_notify_consistency.py` | 件数一致、no_trade非混入、絵文字通知、チェックリスト、市場レジーム、Tier表示、ノートレ/エラー区別 |
| `tests/test_easy_trend_forward_tracking.py` | フォワード記録重複防止、stop/target/time/gap/data_anomaly、PF/勝率/直近20件PF、失敗分離 |
| `tests/test_easy_trend_split_detection.py` | 2:1/3:1/併合検知、taint窓、Risk Avoid化 |
| `tests/test_universe_build_safety.py` | 安全弁、増分優先/週次フル周期、リトライ発動条件、rawマージ、ユニバーススナップショット |
| 既存47件 | スクリーナー、バックテスト、紙トレード、yfinance取得系 |

---

## 12. 既知の制約・限界(明示)

1. **生存者バイアス**: 期待値・出口検証の母集団は現在のTop2000構成。上場廃止・圏外脱落銘柄を含まないため、PF・到達率は上振れ方向。ポイントインタイム検証は未実装(TODO)。
2. **サンプル不足**: 出口検証はTrend Risk 15で約22件、Monsterで約9件。損切り幅・利確幅の統計的根拠としては弱い。
3. **未調整価格**: 分割は検知+除外方式(閾値1.5/0.55)。閾値未満の調整は理論上すり抜ける。
4. **ギャップスルー**: 損切りはstop価格約定を仮定。決算ギャップ等では実損が-15%を超え得る。
5. **手数料・税・スリッページ未控除**。
6. **テーマ判定はハードコード**(`THEME_BY_CODE`/`THEME_KEYWORDS`)。テーマローテーション時は手動見直しが必要(四半期目安)。
7. **yfinance依存**: レートリミット・反映遅延・臨時休場は完全には制御できない。増分優先+リトライ+18:30実行で軽減済み。
8. 週1回のフル再構築が失敗した週はユニバース入替が翌週に持ち越される(日次通知は増分で継続)。
9. フォワード実績は通知終値ベースの仮想記録であり、実際の約定・手数料・税・スリッページとは異なる。

---

## 13. 変更履歴(要約)

| 日付 | 内容 |
|---|---|
| 2026-07-02 | データ日付不一致インシデント対応(既存データ保護・増分フォールバック・stale時エラー通知) |
| 2026-07-02〜03 | 第三者レビューに基づく重大修正: Monster分類のaction一本化、鮮度チェック当日化+行数ゲート、ロット統一(fixed_stop_lot 15%/20%)、分割検知強化+split_taint、Gradeソート数値化、Slack文言安全化、raw保護、期待値の自銘柄除外+デデュープ+注意書き。jpholiday導入、JST明示、E2Eテスト追加 |
| 2026-07-03 | レートリミット障害対応: 増分更新のデフォルト化+週次フル再構築、リトライ/バックオフ、launchd 17:00→18:30、`EASY_TREND_DATA_READY_HOUR_JST=18` |
| 2026-07-03 | v2.1 Phase 1: Slack通知を🟢/⚪/🚨の3分岐に絵文字化、市場レジーム表示、ユニバース日次スナップショットを追加 |
| 2026-07-03 | v2.1 Phase 2: 通知候補のフォワード仮想トラッキング、日次集計、通常通知から独立した失敗警告を追加 |
| 2026-07-03 | v2.1 Phase 3: フォワード実績だけに基づくEarned Risk Tier、Tier別最大損失額、降格優先ルールを追加 |

関連ドキュメント: `docs/easy_trend_daily_operation_manual.md`(運用手順)、`claude_review_pack/10_fix_report.md`(修正報告)、`output/easy_trend_aggressive_rule.md`(Aggressiveルール、自動生成)。
