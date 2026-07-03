# Logic Inventory

## 主要関数と行番号

- `easy_trend_lib.py:305 add_features`: 移動平均、ブレイク、高値安値、出来高/売買代金、レンジ、価格調整異常などを生成。
- `easy_trend_lib.py:404 instrument_type`: ETF、インバースETF、レバETF、個別株を分類。
- `easy_trend_lib.py:419 special_watch_flag`: バイオ/材料株などをspecial_watch対象にする。
- `easy_trend_lib.py:424 add_v2_filter_columns`: ETFフラグ、25/75日線乖離、急騰高ボラフラグを追加。
- `easy_trend_lib.py:443 apply_v2_filters`: インバース除外、レバETF別枠、過熱待ち、avoid、special_watch、テーマETF分離。
- `easy_trend_lib.py:543 score_row`: Trend/Easy/Money Flow/Relative/Theme/Penaltyを合算。
- `easy_trend_lib.py:624 recommended_lot`: 最大損失額から株数を計算。ただし通常モード寄りで8%相当の候補ストップを使う。
- `generate_today_easy_trend_evaluation.py:84 trend_grade`
- `generate_today_easy_trend_evaluation.py:97 easy_grade`
- `generate_today_easy_trend_evaluation.py:110 timing_grade`
- `generate_today_easy_trend_evaluation.py:124 theme_grade`
- `generate_today_easy_trend_evaluation.py:135 risk_grade`
- `generate_today_easy_trend_evaluation.py:147 final_grade`
- `generate_today_easy_trend_aggressive.py:71 base_conditions`
- `generate_today_easy_trend_aggressive.py:86 aggressive_grade`
- `generate_today_easy_trend_aggressive.py:115 aggressive_action`
- `run_easy_trend_daily_and_notify.py:150 is_jp_market_closed`
- `run_easy_trend_daily_and_notify.py:163 previous_market_day`
- `run_easy_trend_daily_and_notify.py:170 expected_latest_data_date`
- `run_easy_trend_daily_and_notify.py:175 latest_data_status`
- `run_easy_trend_daily_and_notify.py:274 lot_text`
- `run_easy_trend_daily_and_notify.py:284 lot_plan`
- `run_easy_trend_daily_and_notify.py:298 classify_aggressive`
- `run_easy_trend_daily_and_notify.py:316 buy_judgement`
- `run_easy_trend_daily_and_notify.py:463 make_report`
- `run_easy_trend_daily_and_notify.py:792 build_slack_summary`
- `run_easy_trend_daily_and_notify.py:888 error_report`

## Grade判定条件

Trend Gradeは20日/60日/年初来高値更新、25日線上、75日線上、20日リターン15%以上、60日リターン30%以上、TOPIX比20日+8%以上で加点し、9点S、7点A、5点B、3点C。

Easy Gradeは25日線上率85%以上、陽線率55%以上、上昇日率55%以上、平均回復日数2.5以下、高値/安値切り上げ、+3%到達平均日数4以下、20日ドローダウン-10%以上で加点し、8点S、6点A、4点B、2点C。

Timing Gradeは除外/レンジならD、レバETF/special/theme ETFならC、25日線乖離25%以上・5日+30%以上・20日+80%以上ならC。20日高値から-3%から-12%の押し目かつ25日線上ならS。25日線上かつ5日+15%未満ならA。それ以外B。

Theme Gradeは半導体/AI/メモリ/電線/データセンターを優先し、theme_score 8以上ならS、それ以外A。電力インフラ/ロボット/防衛/宇宙/銅はA。その他テーマありB、なしD。

Risk GradeはインバースETF/価格調整異常ならAvoid。レバETF/special_watch/avoid、25日線乖離25%以上、20日+80%以上ならHigh。終値安値寄り、上ヒゲ、売買代金20日平均1億円未満ならMedium。それ以外Low。

## Aggressive条件

Aggressive Buy Candidateの基礎条件:

- individual_stock
- Risk GradeがAvoidではない
- v2_actionがexcluded_inverse_etf、leveraged_etf_watch、special_watch、avoidではない
- Trend Grade S/A
- Easy Grade S/A
- Theme Grade S/A
- Expectancy Grade B以上
- PF 2.0以上
- +10%到達率60%以上
- 20日平均リターン+5%超

Aggressive Action:

- aggressive_buy_candidate: Aggressive Grade S/A、Timing S/A/B、25日線乖離25%未満。
- aggressive_watch: Aggressive Grade S/A/Bだが買い位置ではない。
- aggressive_no_trade: 期待値はあるが条件不足。
- exclude: 除外。

Monster Trend Candidateは通知側で、Trend S、Theme S、Expectancy S/A、PF 2.5以上を満たすと分類されます。ただし`classify_aggressive()`の判定順では、`aggressive_buy_candidate`が先に返るため、Monster分類が埋もれる可能性があります。Claudeに確認してほしい点です。

## 除外条件・Risk Avoid

`apply_v2_filters()`は以下を反映します。

- インバースETF: excluded_inverse_etf
- レバETF: leveraged_etf_watch
- 急騰過熱: wait_pullback
- 長い上ヒゲ、ギャップアップ陰線、売買代金急増後に弱い終値、小型材料株ピークアウト: avoid
- special_watch: バイオ/赤字材料株などを分離
- テーマETF: theme_etf_watch

## データ鮮度チェック

`expected_latest_data_date()`は実行日の前市場営業日を期待データ日付とします。土日、1/1から1/3、12/31、`jpholiday`が使える場合の日本祝日を閉場日扱いにします。

`latest_data_status()`は`data/processed/top2000_daily/top2000_daily.csv`の最大日付を取得し、期待日より古ければ`is_stale=True`にします。`main()`は`is_stale`なら通常通知ではなく例外扱いにし、`error_report()`を送ります。

## Slack通知分岐

- 通常通知: データ鮮度OK、最新日出力一式あり、レポート/JSON保存後に短文通知。
- ノートレ通知: 通常通知の一種。買い候補0件なら「今日の行動：ノートレ」「今日買える銘柄: なし」と表示。
- データ異常通知: データが古い、必要出力がない、JSON保存失敗などで`error_report()`を通知。

## ロットとexitの通知

通知側の`lot_plan()`はTrend Risk 15なら-15%損切り/+25%利確、Monsterなら-20%/+30%で、1万円/2万円/3万円の株数を表示します。候補なしの日はロット表は出ません。

注意点: `generate_today_easy_trend_aggressive.py`内の`aggressive_lot_10k/20k`は`easy_trend_lib.recommended_lot()`由来で、15%/20%固定損切りではありません。Slack通知側のロット計算とは前提が異なるため、Claudeに整合性確認を依頼したいです。
