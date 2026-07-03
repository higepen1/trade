# Recent Incident: 2026-07-02 Data Date Mismatch

## 発生した問題

2026-07-02の日次実行で、データ取得が部分失敗したにもかかわらず、古い最新日2026-06-30のデータを使って通常通知が送られました。

ログ上の該当箇所:

```text
2026-07-02 17:00:54 Top2000日足更新
partial_fetch_universe=332 existing_processed_codes=2000 kept_existing=1
2026-07-02 17:01:18 Easy Trend評価生成 latest_date: 2026-06-30
2026-07-02 17:02:43 Aggressiveレポート生成 latest_date: 2026-06-30
2026-07-02 17:02:46 Slack通知成功
```

## 原因

- `build_top2000_universe.py`の全銘柄取得が332/4268銘柄だけ成功。
- 既存CSV保護ロジックが発動し、`data/processed/top2000_daily/top2000_daily.csv`が更新されなかった。
- 通知側は当時、最新日が期待日より古いことを通常通知前に十分に止められていなかった。
- 結果として、2026-07-02実行なのに2026-06-30データで通常通知された。

## 影響

- 運用者が当日最新データだと誤認するリスク。
- 6月30日時点の候補、Risk、テーマ状態で7月2日の判断をしてしまうリスク。
- 「候補なし」通知であっても、データ異常とノートレが混同されるリスク。

## 修正内容

### `build_top2000_universe.py`

- `MIN_ACCEPTABLE_UNIVERSE = 1600`
- `MIN_ACCEPTABLE_LATEST_ROWS = 1600`
- 全銘柄取得が部分失敗した場合、既存Top2000だけを短期間で増分更新する`try_incremental_existing_update()`を追加。
- 増分更新後の最新日が前回最新日以下、または最新日銘柄数が1600未満なら採用しない。
- 増分更新成功時は`incremental_update=1`を出力。
- 増分更新できない場合は既存データ保持として`kept_existing=1`を出力。

### `run_easy_trend_daily_and_notify.py`

- `is_jp_market_closed()`、`previous_market_day()`、`expected_latest_data_date()`を追加。
- 通知前に`latest_data_status()`で最新データ日と期待データ日を比較。
- `latest.date() < expected`なら通常通知を作らず例外化。
- 例外時は`error_report()`を通知し、通常のノートレ通知とは分ける。
- JSON保存時の日付シリアライズ補助として`json_safe_status_value()`を導入。

## 関連ファイル

- `build_top2000_universe.py`
- `run_easy_trend_daily_and_notify.py`
- `scripts/run_easy_trend_daily.sh`
- `docs/com.easytrend.daily.plist.example`
- `logs/easy_trend_daily.log`
- `output/top2000_universe_build_report.md`
- `output/daily_slack_report_2026-06-30.md`
- `output/daily_slack_report_2026-07-02.md`

## 関連ログ

`logs/easy_trend_daily.log`には以下が残っています。

- 2026-07-01: `partial_fetch_universe=399 ... kept_existing=1`
- 2026-07-02 17:00: `partial_fetch_universe=332 ... kept_existing=1`
- 2026-07-02 17:01以降: `latest_date: 2026-06-30`
- 2026-07-02 17:02: 通常通知成功
- 2026-07-02 18:37: `skip-run`時に2026-07-02出力不足でエラー通知
- 2026-07-02 18:39: JSON date serializableエラー
- 2026-07-02 18:40: `daily_slack_report_2026-07-02`保存成功、no-slackで完了

## 追加されたテスト

現時点の`tests/`配下には、今回のデータ鮮度・部分取得失敗・Slack分岐に直接対応するテストファイルは見当たりませんでした。`python3 -m pytest`は47件通過していますが、対象は既存のスクリーナー、バックテスト、紙トレード、yfinance取得などです。

## まだ残るリスク

- `expected_latest_data_date()`は「実行日の前市場営業日」を期待します。平日18時台に当日データを期待すべきか、翌朝運用で前営業日を期待すべきか、運用仕様と一致しているか要確認。
- `jpholiday`が未導入の場合、日本の祝日は判定できず土日と年末年始だけになります。
- 東証の臨時休場、半日立会、yfinance反映遅延には完全対応していません。
- 最新日銘柄数1600という閾値は経験則であり、妥当性検証が必要。
- `kept_existing=1`自体はログに残るが、通常通知を止めるためには最新日チェックが確実に動く必要があります。
- 現行テストでこのインシデント再発を防げるかは不十分です。

## Claudeに確認してほしい点

- 「前市場営業日」の判定が日本市場カレンダーとして妥当か。
- 祝日、土日、年末年始、臨時休場に耐えられるか。
- データ取得が一部失敗した時に、古いデータで通常通知しない設計になっているか。
- 最新日銘柄数1600未満の安全弁は妥当か。
- 332/4268のような部分取得失敗を確実に検知できるか。
- Slack通知でデータ異常が通常のノートレと明確に区別されるか。
- データ鮮度・部分取得失敗・通知分岐のユニットテストをどう追加すべきか。
