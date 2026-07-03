# Strategy Summary

## 戦略目的

Easy Trend Bot v2 / Trend Aggressive Modeは、日本株Top2000の中から、強いテーマ・資金流入・トレンド・過去類似期待値・タイミングが揃った銘柄だけを通知する戦略です。毎日売買するBOTではなく、候補なしの日はノートレを許容します。

優先順位は、銘柄選定、テーマ・資金流入、トレンドの強さ、簡単さ、タイミング、ロット管理、テクニカルです。

## 対象市場と時間軸

- 対象: 日本株Top2000
- 足種: 日足
- 想定保有: 20から80営業日
- 主力: 最大60営業日
- Monster: 最大80営業日

## 対象外銘柄

- レンジ銘柄
- 弱い反発銘柄
- 出来高が薄い銘柄
- テーマ性が弱い銘柄
- 低ボラ優待株
- インバースETF
- レバETF本体
- special_watch
- avoid / X

## Gradeの意味

- Trend Grade: 20日高値更新、60日高値更新、年初来高値更新、25日線上、75日線上、20日/60日リターン、TOPIX比。
- Easy Grade: 25日線上の日数、陽線率、上昇日率、押し目の浅さ、下落後の戻り、高値安値切り上げ、+3%へ離れやすいか。
- Timing Grade: 押し目、再加速、高値圏、過熱、レンジ、崩れ。
- Theme Grade: 半導体、メモリ、AI、データセンター、電線、電力インフラ、ロボット、防衛、宇宙、銅などのテーマ性。
- Risk Grade: 上ヒゲ、終値安値寄り、ギャップアップ陰線、急騰過熱、低流動性、価格調整異常、ETF、special_watchなど。
- Expectancy Grade: 類似件数、20/40日平均リターン、PF、+10%/+20%到達率、-8%到達率、MFE/MAE。

## Candidate分類

- Aggressive Buy Candidate: Trend/Easy/ThemeがS/A、Expectancy B以上、PF 2.0以上、+10%到達率60%以上、20日平均リターン+5%以上、Risk Avoidではなく、過熱しすぎていない候補。
- Monster Trend Candidate: Trend S、Theme S、Expectancy A以上、PF 2.5以上、+10%到達率65%以上の本命限定候補。高リスク許容。
- Aggressive Watch: 銘柄としては良いが、25日線乖離が大きい、短期過熱、DANGER、押し目/再加速未確認などですぐ買わない候補。

## エントリー条件

BOT上の買い候補に加え、TradingViewでAGG BUYを確認する前提です。WATCHは監視、DANGERは買わない扱いです。

## エグジット条件

- Trend Risk 15: 初期損切り-15%、利確+25%、最大保有60営業日。
- MA Trend Hold: 初期損切り-15%、25日線を2日連続で終値割れたら撤退候補、高値から-15%下落で撤退候補、最大保有80営業日。
- Trend Risk 20 Monster: 初期損切り-20%、利確+30%、最大保有80営業日。
- Exit A: 比較用。+10%到達後に建値撤退。

## ロット管理

100株固定は禁止。最大損失額から株数を逆算します。

- 通常Aggressive: 最大損失1万円
- 本命: 最大損失2万円
- Monster: 最大損失3万円まで
- Trend Risk 15: 株数 = 許容損失額 ÷ 買値 ÷ 15%
- Monster: 株数 = 許容損失額 ÷ 買値 ÷ 20%

## 禁止事項

100株固定、候補なしの日の無理買い、DANGER買い、Aggressive Watchの反発確認なし買い、インバースETF買い、レバETF本体買い、special_watch買い、avoid / X買い、スコアの頻繁な調整は禁止です。

## 人間の最終確認

TradingViewインジケーターは銘柄選定そのものではなく、Codexで選ばれた候補の最終確認に使います。確認項目はAGG BUY、WATCH、DANGER、MA EXIT、25日線乖離、高値からの押し率、25日線2日連続割れです。
