# Easy Trend Bot v2 修正報告

作成日: 2026-07-02 / 作成者: Claude(第三者レビュー後の修正実施)

## 1. 修正した重大不備

1. **Monster分類バグ**: Aggressive基礎条件を満たさない銘柄(no_trade/exclude相当)が通知側でMonster扱い→買い候補に昇格し得た問題。買い候補の正を`aggressive_action`に一本化し、通知側の独自昇格を廃止。
2. **データ鮮度チェックの1日穴**: 前営業日期待のため、17時実行で当日取得が失敗しても前日データで通常通知され得た問題。営業日×確定時刻(既定17時JST、環境変数で変更可)以降は当日を期待するよう修正。加えて最新日銘柄数1600未満を通知前ゲート化。
3. **ロット計算の3系統不一致**: Slack(15/20%)・Aggressiveレポート(約8%)・出口検証(8%固定サイジング)の前提を、出口ルールの損切り率(通常15% / Monster20%)に完全統一。予算超過時は「見送り」表示。
4. **株式分割の検知漏れ**: 検知閾値を4.0倍/0.25倍→1.5倍/0.55倍に強化し、2:1・3:1分割と併合を捕捉。イベント前後(前85/後75営業日)を`split_taint`として期待値プール・出口検証から除外し、当日候補はRisk Avoid化。
5. **Gradeソートの辞書順バグ**: SがA/B/C/Dより後ろに並ぶ問題を`GRADE_RANK`による数値ソートで修正(検証のシグナル選択にも影響していた)。
6. **Slack通知文言**: 「今日の行動:買う」を廃止し「買い候補あり(TradingView確認後に判断)」へ。最終確認チェックリスト、データ日不一致警告、期待値注意書きを追加。
7. **full rebuild安全弁とraw破壊**: 全銘柄再構築時にも最新日行数ゲートを適用。増分更新時のraw CSVを既存とマージ保存し履歴破壊を防止。
8. **通知とレポートの件数不整合**: Buy/Monster/Watch件数をすべてaction基準に統一。安全フィルタで降格した場合は件数と理由をレポートに明記。
9. **期待値検証の統計的問題**: 自銘柄除外・同一銘柄近接日デデュープ(約20営業日)を実装。生存者バイアス等の注意書きをレポート・通知に常設。

## 2. 変更ファイル一覧

- `easy_trend_lib.py`: GRADE_RANK/grade_sort_key、fixed_stop_lot(15/20%統一ロット)、分割検知強化+split_taint列
- `run_easy_trend_daily_and_notify.py`: 鮮度チェック当日化、行数ゲート、classify/buy_judgementのaction一本化、ロット統一、文言・チェックリスト・警告、件数統一、エラー通知強化
- `generate_today_easy_trend_aggressive.py`: monster_buy_candidate action新設、ロット15/20%化、Gradeソート修正、Monster節追加、ルールMD更新
- `generate_today_easy_trend_evaluation.py`: split_taint→Risk Avoid、価格異常ログ、Gradeソート修正
- `analyze_easy_trend_historical_expectancy.py`: 自銘柄除外、近接日デデュープ、taintプール除外、注意事項ヘッダ、Gradeソート修正
- `validate_easy_trend_aggressive_exit.py`: ルール別stop%サイジング、シグナル選択のGradeソート修正、taint除外、today_reportsのロット/Monster統一
- `build_top2000_universe.py`: 最新日行数の安全弁、rawマージ保存、ログマーカー追加
- `tests/test_easy_trend_freshness.py`(新規)、`tests/test_easy_trend_actions_and_lots.py`(新規)、`tests/test_easy_trend_split_detection.py`(新規)、`tests/test_easy_trend_notify_consistency.py`(新規)、`tests/test_universe_build_safety.py`(新規)

## 3. 修正内容詳細

### 3.1 Monster分類バグ

- `generate_today_easy_trend_aggressive.py`に`monster_conditions()`(Trend S / Theme S / Expectancy A以上 / PF 2.5以上 / +10%到達率65%以上)を追加し、`aggressive_action()`が**aggressive_buy_candidate条件(=基礎条件込み)を満たした場合のみ**`monster_buy_candidate`を返すようにした。MonsterはBuy候補の部分集合。
- `run_easy_trend_daily_and_notify.py`の`classify_aggressive()`をactionの単純写像に変更。Trend/Theme/PFによる独自Monster判定を全廃。
- `buy_judgement()`はaction∈{monster_buy_candidate, aggressive_buy_candidate}のみ買い候補とし、通知側の追加条件は**降格(買わない)のみ**に使用。no_trade/exclude/avoid/special_watch/ETF除外/Risk Avoidは構造上買い候補に入らない(special_watchは`is_bad()`にも追加し多重防御)。
- Monsterロット(-20%/+30%)は`aggressive_action == "monster_buy_candidate"`の行にのみ適用される。

### 3.2 データ鮮度チェック

- `expected_latest_data_date()`: 当日が営業日かつ実行時刻が`EASY_TREND_DATA_READY_HOUR_JST`(既定17)以降なら**当日**を期待。それ以外は前営業日。
- `latest_data_status()`: `latest_rows >= 1600`(`MIN_NOTIFY_LATEST_ROWS`)ゲートと重要銘柄(285A/8035)存在チェックを追加。latest_data_date / expected_data_date / latest_rows / is_stale / rows_ok / missing_criticalを毎回INFOログに出力。
- `main()`: `is_stale`または`rows_ok=False`で通常通知を作らず`error_report()`に分岐。
- jpholiday未導入時は初回にWARNINGログ(土日・12/31・1/1〜1/3のみ判定になる旨)。**現環境はjpholiday未導入**のため導入を推奨(§8)。
- 2026-07-01型のインシデント(当日失敗・前日データ)は、17時以降実行なら`is_stale=True`で確実に止まることをテストで確認。

### 3.3 ロット計算

- 共通関数`easy_trend_lib.fixed_stop_lot(close, max_loss, stop_pct)`: 株数=最大損失額÷(買値×損切り率)。1株でも予算超過なら「見送り(1株の想定損失N円が予算超過)」(株数0)。ラベルに「単元未満株前提」を明記。
- Slack通知(`lot_plan`)・Aggressiveレポート(`aggressive_lot_10k/20k`)・出口検証(`apply_sizing`)・today_reportsの全てをこの関数/同一率(TREND_STOP_PCT=0.15、MONSTER_STOP_PCT=0.20)に統一。Slackとレポートの株数一致はテストで担保。
- 出口検証の`apply_sizing`はルール別stop%(`RULE_STOP_PCT`)で株数を計算。再生成後、「最大損失1万円」の実最大損失は-9,963円(Trend Risk 15)/-9,821円(Monster)と名目どおりに収束(旧: -18,616円/-24,902円)。
- 注: 旧`recommended_lot`/lib側`apply_sizing`(8%基準)はv1比較用スクリプト(enhance_easy_trend_v2等)が使用しているため残置。Aggressive系統からは全て排除済み。

### 3.4 株式分割・価格調整

- 検知閾値: `high/prev >= 1.5` または `low/prev <= 0.55`(旧: 4.0 / 0.25)。2:1(0.5)・3:1(0.33)分割、併合を捕捉。合成データでのテストあり。
- `split_taint`列: イベント前85営業日(未来リターン最大80日の汚染範囲)〜後75営業日(MA75の汚染範囲)を汚染期間としてマーク。
- 除外: 期待値プール(5,868行除外)・出口検証シグナル(5,877行除外)からtaint行を除去。当日候補は`risk_grade=Avoid`→aggressive X→exclude。
- ログ: `price_adjustment_anomaly_days=267 anomaly_codes=79 split_taint_today=22`(評価)、`expectancy_pool_split_taint_excluded`、`exit_validation_split_taint_excluded`。
- 調整済み価格(auto_adjust=True)への全面切替は既存検証を大きく変えるため今回は見送り、検知強化+除外方式を採用(指示の代替案(2)に準拠)。TODOとして残す。

### 3.5 Gradeソート

- `easy_trend_lib.GRADE_RANK = {"S":0,"A":1,"B":2,"C":3,"D":4,"X":5}`と`grade_sort_key()`を追加。
- 修正箇所: aggressive(buy/watch/normal_cannotソート)、evaluation(全体ソート・総合ランキング)、expectancy(期待値上位・テーマ表・top_codes)、validate(`aggressive_signals`の1日1銘柄選択 — **S優先が検証結果に影響するためシグナル数が151→156に変化**)。notify側のjudgementソートも明示的順序マップに変更。

### 3.6 Slack通知文言

- 「今日の行動:買う」→「今日の判断:買い候補あり(TV確認後に判断)」(レポートは「買い候補あり(TradingView確認後に判断)」)。
- 買い候補ブロック直下に5項目の最終確認チェックリスト(TradingViewでAGG BUY表示 / DANGERなし / 25日線乖離 / 寄り付き価格で株数再計算 / 決算・材料・出来高)をSlack・レポート両方に常設。
- 実行日≠データ日のとき「⚠️ 注意:実行日とデータ最新日が異なります。新規買いは慎重判断。」をタイトル直下に表示。
- エラー通知は「🚨【Easy Trend ERROR / データ異常】」+「これは通常のノートレ通知ではありません。本日の新規買い判断は行わないでください。」でノートレと明確に区別。
- 期待値注意書き「※ Expectancy/PFは参考情報(生存者バイアス等で上振れの可能性)。買い根拠にしない。」を通知・レポートに常設。

### 3.7 full rebuild / raw上書き

- `should_keep_existing(universe, latest_rows)`: ユニバース数<1600 **または** 最新日銘柄数<1600で既存保護(旧はユニバース数のみ)。
- `write_raw_frames(frames, merge_existing=True)`: 増分更新時は既存rawと日付indexでマージ(keep=last)し、5年分の履歴を保持。full rebuild時は従来通り全量上書き。
- ログマーカー: `full_rebuild_success_count` / `latest_rows` / `kept_existing` / `incremental_update` / `raw_preserved` / `raw_merged` を全経路で出力。

### 3.8 通知とレポート整合性

- Buy件数=action∈{monster_buy_candidate, aggressive_buy_candidate}、Monster件数=monster action、Watch件数=aggressive_watch actionに統一(レポート§3とSlack結論行が同一ソース`payload["counts"]`)。
- 安全フィルタ降格が発生した場合は「通知上の買い候補(安全フィルタ後):N件(M件を安全フィルタで降格)」と降格銘柄・理由をレポートに明記し、Slackの理由欄にも「安全フィルタ降格M件」を表示。
- 一致性はテスト(`test_counts_match_between_report_and_payload`、`test_slack_summary_matches_payload_counts`)で担保。

### 3.9 期待値検証の注意書き

- 期待値MDヘッダに注意事項6項目(参考情報である旨 / 生存者バイアス・look-ahead universe / デデュープ済みでも独立性非保証 / コスト未控除 / taint除外済み / ポイントインタイム再検証TODO)を常設。
- 実装済み改善: 自銘柄除外(類似プールから自コードを除去)+同一銘柄近接日デデュープ(28暦日≒20営業日で1件)。
- 未実装(TODO): ユニバース構成の日次スナップショットによるポイントインタイム検証、手数料・スリッページ控除。

## 4. 追加・更新したテスト

- `tests/test_easy_trend_freshness.py`(15件): 平日17:00当日期待 / 17:00前は前営業日 / 月曜→前週金曜 / 土日 / 年末年始 / 環境変数上書き / jpholiday未導入時の挙動と警告 / 鮮度OK通過 / 1日古→stale / 確定前は前日許容 / 行数不足ゲート / 重要銘柄欠落検知。
- `tests/test_easy_trend_actions_and_lots.py`(20件): Monsterが基礎条件必須であること / no_trade・exclude・special_watch・Risk Avoidが買い候補にならないこと / 通知側が昇格しないこと(降格のみ) / stop15%で66株・20%で50株 / 予算超過→見送り / SlackとレポートのロットI一致(通常・Monster) / GRADE_RANK順序 / `aggressive_signals`のS優先選択。
- `tests/test_easy_trend_split_detection.py`(7件): 2:1・3:1・併合の検知 / 通常変動の非検知 / taint窓の前後カバー / taint行のRisk Avoid→exclude / プール除外。
- `tests/test_easy_trend_notify_consistency.py`(10件): 高PFのno_tradeが買い候補に混入しない / レポート・payload・Slackの件数一致 / 「今日の行動:買う」不使用 / チェックリスト表示 / データ日不一致警告 / Monsterロット20%・通常15% / ノートレ通知がエラーと混同されない / エラー通知の明確性。
- `tests/test_universe_build_safety.py`(7件): 最新日行数ゲート / 部分取得時の既存保護 / 健全時の通過 / 初回ブートストラップ / 増分raw履歴保持 / full rebuild上書き。

## 5. 検証結果

- pytest: **110 passed, 1 skipped**(skipはjpholiday導入時のみ実行される祝日テスト)。既存47件も全て通過。
- dry-run: `python3 run_easy_trend_daily_and_notify.py --skip-run --no-slack` → exit 0。鮮度ログ`latest_data_date=2026-07-02 expected_data_date=2026-07-02 latest_rows=1987 is_stale=False rows_ok=True missing_critical=-`を確認。レポート・JSON保存成功。
- 機密情報チェック: 指定の検査パターン(通知先URL・認証値・各種キー文字列)でoutput / logs / claude_review_packを走査 → **ヒット0件**(本報告書のこの記述自体を除く)。.envは読んでいない。実URL・トークンの表示・保存なし。

## 6. 再生成したレポート・検証結果

- `output/today_easy_trend_evaluation_2026-07-02.md/csv`(分割taint 22銘柄がRisk Avoid化)
- `output/easy_trend_historical_expectancy_2026-07-02.md/csv`(自銘柄除外・デデュープ・taint除外5,868行・注意事項付き)
- `output/today_easy_trend_aggressive_2026-07-02.md/csv`(buy=0 monster=0 watch=0。Monster節・ロット注記付き)
- `output/easy_trend_aggressive_exit_validation.md/csv`(シグナル156件。ルール別stop%サイジングで「最大損失1万円」の実最大損失が名目内: Trend Risk 15→-9,963円、Monster→-9,821円。旧は約1.9〜2.5万円)
- `output/easy_trend_recovery_after_drawdown.md`
- `output/daily_slack_report_2026-07-02.md/json`(新フォーマット)
- 注: サイジング修正・taint除外・S優先ソートにより検証数値は前回(151件)から変化した。悪化ではなく前提修正による変化であり、こちらが正。

## 7. まだ残るリスク

- **生存者バイアスは残存**: 期待値・出口検証の母集団は依然「現在のTop2000」。ポイントインタイムのユニバース履歴が無い限り、PF・到達率は上振れ方向。日次スナップショット保存を開始し、数ヶ月後にas-of検証へ移行するのが根本対策。
- **サンプル不足**: Trend Risk 15は22件、Monsterは9件。-15%/-20%損切り・+25%/+30%利確の統計的根拠としては不十分。特にMonsterロット(3万円)は当面控えめ運用を推奨。
- **未調整価格のまま**: 検知+除外方式のため、閾値(1.5/0.55)をすり抜ける約1.5:1.1分割等は理論上残る。調整済み価格への移行がTODO。
- **ギャップスルー**: 損切りはstop価格での約定を仮定。決算ギャップ等では-15%指定でも実損が拡大し得る(検証MDに注記済み)。
- **taintの副作用**: 正当な分割をした優良銘柄も約75営業日は候補から外れる(データ品質優先の意図的仕様)。値幅制限4倍拡大などの稀な正常急騰を誤検知する可能性もある。
- **jpholiday未導入**(現環境): 祝日明けに偽のstaleエラー通知が出る可能性(安全側だが狼少年化に注意)。
- **yfinance依存**: 全銘柄再取得の部分失敗自体は今後も起こる。フォールバックは強化したが、増分更新をデフォルト経路にする再設計は未実施。

## 8. 実運用上の注意

1. `pip install jpholiday` を実行環境(launchdが使うpyenv 3.11.8)に導入すること。
2. データ確定時刻を変えたい場合は`.env`等で`EASY_TREND_DATA_READY_HOUR_JST`を設定(既定17)。
3. 通知の「買い候補あり」はTradingView確認後にのみ行動する。チェックリスト5項目を必ず実施。
4. 株数は寄り付き価格で再計算する(通知の株数は前日終値ベース)。単元未満株(S株等)前提。
5. 「見送り(予算超過)」表示の銘柄は1株でも買わない。
6. Monster候補(-20%/3万円)は検証9件のため、当面は通常ロット(1万円)で試すことを推奨。
7. 🚨エラー通知が来た日は判断しない。ノートレ通知(通常フォーマット)とは別物。
8. 期待値・PFは参考情報。損切り幅・ロットの根拠は「最大損失額」のみに置く。

## 追記(2026-07-03): 最終安全修正

セルフレビューの最優先項目を追加対応した。

1. **jpholiday導入**: 対話シェル(Framework Python 3.13)とlaunchd実行環境(pyenv 3.11.8)の両方に導入し、`import jpholiday`と2026-07-20(海の日)の祝日判定を確認。`requirements.txt`を新規作成し、運用手順書§3.0に事前準備として明記。
2. **jpholiday未導入時の警告強化**: ログに加え、日次レポート§1・Slack本文・エラー通知本文に「⚠️ jpholiday未導入のため、日本の祝日判定が不完全です…」を表示(`jpholiday_available()`+`JPHOLIDAY_WARNING`)。statusのJSONにも`jpholiday_available`を記録。
3. **JST明示**: `ZoneInfo("Asia/Tokyo")`ベースの`now_jst()`を導入し、`expected_latest_data_date()`・レポート実行時刻・Slackタイトル・データ日警告・エラー通知の全日時判定をJST基準に統一。`EASY_TREND_DATA_READY_HOUR_JST`の意味と一致。
4. **main()ゲートのE2Eテスト**: `tests/test_easy_trend_main_gate.py`を追加(3件)。run_steps/post_slack/load_dotenvをモックし、(a)stale時にerror_report送信・通常レポート非生成・exit 1、(b)latest_rows<1600(実閾値)で同様、(c)鮮度4項目のログ出力、を検証。加えてjpholiday警告の通知到達テスト2件。
5. **文言修正**: Slackの「◎ 買い接近」→「◎ 条件接近（監視）」。v1系レポート2種(`generate_today_easy_trend_candidates.py`、`enhance_easy_trend_v2.py`)の冒頭に旧8%ロット基準の注意書きを追加。
6. **検証**: pytest 115 passed / 1 skipped(skipは「jpholiday未導入時」テストで、導入済みのため対象外化)。dry-run正常(7:29 JST実行→前営業日期待で通過、データ日警告表示を確認)。`EASY_TREND_DATA_READY_HOUR_JST=7`での実機テストで当日期待→stale→🚨エラー通知・exit 1を確認。機密スキャン0件。

## 9. 次にClaude自身が再レビューすべき観点

1. ユニバース日次スナップショットの実装と、as-ofメンバーシップでの期待値・出口検証の再計算(生存者バイアスの定量化)。
2. 調整済み価格(auto_adjust=True)への移行影響評価と、taint方式との検知率比較。
3. `expected_latest_data_date`の半日立会・臨時休場・yfinance遅延ケース(実運用ログを数週間観測後に判定)。
4. 安全フィルタ降格(`demoted_by_safety`)の発生頻度。頻発するならaggressive側の条件へ吸収すべき。
5. デデュープ後の実効サンプル数分布と、Expectancy Grade閾値(10/15/20件)の再調整。
6. 通知文の文字数上限(2800字)とチェックリスト・警告の共存(買い候補3件+降格ありの日に切り詰めが起きないか)。
7. 旧比較用スクリプト(enhance_easy_trend_v2等)の8%サイジングが残る点の整理(削除またはAggressive系と同一基準化)。
