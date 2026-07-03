# 日本株スイング用 銘柄選別ツール

前日売買代金上位の日本株から、5〜20営業日で値幅を狙える銘柄を抽出し、TradingView用ウォッチリストを作成します。

このツールは自動売買BOTではありません。注文機能はありません。候補をTradingViewへ登録し、日足確定後のE強相当のエントリー条件を待つための監視補助ツールです。

## 簡単トレンド銘柄BOT

新しい主戦略は `Easy Trend Stock Bot` です。難しい銘柄を上手く売買するのではなく、今一番簡単そうな強トレンド銘柄だけを選びます。

v2の正式運用は `Trend Aggressive Mode` 中心です。Normal Modeは参考、Exit Aは安全確認用・比較用に降格します。強トレンド戦略では-8%損切りが浅すぎる可能性が高いため、主力出口は `Trend Risk 15`、補助出口は `MA Trend Hold`、`Trend Risk 20 Monster` は本命限定とします。

正式ルールは [docs/easy_trend_v2_official_rule.md](/Users/hanamizuki/Documents/06_趣味/trade/docs/easy_trend_v2_official_rule.md) を参照してください。

```bash
python3 generate_today_easy_trend_candidates.py
python3 validate_easy_trend_strategy.py
python3 analyze_easy_trend_common_patterns.py
python3 generate_today_easy_trend_aggressive.py
python3 validate_easy_trend_aggressive_exit.py
```

詳細は [docs/easy_trend_strategy.md](/Users/hanamizuki/Documents/06_趣味/trade/docs/easy_trend_strategy.md) を参照してください。

### Easy Trend v2 正式方針

- 主力: Trend Aggressive Mode
- 参考: Normal Mode
- 主力出口: Trend Risk 15
- 補助出口: MA Trend Hold
- 本命限定: Trend Risk 20 Monster
- 比較用: Exit A
- ロット: 最大損失額から逆算
- 禁止: 100株固定

最大損失1万円ベースの検証では、Exit Aは24件、平均+4.12%、勝率45.83%、PF2.37、最大DD-43,389円。Trend Risk 15は平均+11.52%、勝率66.67%、PF4.56、最大DD-19,139円。MA Trend Holdは平均+8.77%、勝率59.09%、PF4.45、最大DD-20,636円でした。

-8%到達後も最終プラス68.48%、+10到達71.74%、+20到達65.22%。-12%到達後も最終プラス63.01%、+10到達65.75%、+20到達63.01%。このため、-8%損切りは主力から外し、損切り幅を広げる代わりに株数を小さくします。

## ディレクトリ構成

```text
.
├── jp_swing_screener/
│   ├── __init__.py
│   └── screener.py
├── sample_data/
│   └── jp_stocks_daily_sample.csv
├── tests/
│   └── test_screener.py
├── tools/
│   └── generate_sample_csv.py
├── screen_stocks.py
└── README.md
```

## 入力CSV

1銘柄につき76営業日以上の日足データを用意してください。CSVは縦持ち形式です。
ツールはCSVに含まれる各銘柄の最終取引日を「前日」として扱い、その売買代金で上位100銘柄を抽出します。

|列|内容|例|
|---|---|---|
|`date`|取引日|`2025-05-23`|
|`code`|銘柄コード|`7203`|
|`name`|銘柄名|`サンプル自動車`|
|`open`|始値|`2800.00`|
|`high`|高値|`2850.00`|
|`low`|安値|`2780.00`|
|`close`|終値|`2830.00`|
|`volume`|出来高|`7000000`|
|`market`|市場情報。省略可能。TradingView出力は東証向けに`TSE`へ正規化|`TSE`|

サンプルCSVは架空銘柄の合成データです。実在銘柄の投資判断には使えません。

## 実行方法

外部ライブラリは不要です。Python 3.11で動作確認しています。

```bash
python3 screen_stocks.py \
  --input sample_data/jp_stocks_daily_sample.csv \
  --output-dir output \
  --watchlist-size 15
```

出力:

|ファイル|内容|
|---|---|
|`output/screening_all.csv`|前日売買代金上位100銘柄の評価結果|
|`output/tradingview_watchlist.csv`|ウォッチリスト採用銘柄|
|`output/excluded_stocks.csv`|除外銘柄と除外理由|
|`output/tradingview_watchlist.txt`|TradingView貼り付け用コード|
|`output/report.md`|Markdownレポート|

CSV出力の基本ヘッダーは日本語です。金額は円、比率は各列名に記載した単位で出力します。
検証しやすいよう、配点別の列は`liquidity_score`、`volatility_score`、`volume_score`、`pullback_score`、`trend_score`、`upside_score`、`momentum_score`、`penalty_score`の英語名で出力します。

TradingView用コードは東証銘柄向けの`TSE:銘柄コード`形式で、カンマ区切りです。

```text
TSE:7203,TSE:8306
```

## 紙トレード記録

`paper_trade_log.py`は、日本株スイング戦略の紙トレード結果を`data/paper_trade_log.csv`へ残すための記録用CLIです。候補ごとの判断理由、Eからの経過営業日、上値余地、リスク幅、結果を同じ列で蓄積し、あとで勝ちやすい条件・負けやすい条件を分析しやすくします。

この機能は記録用です。売買推奨、自動売買、発注、スクリーニング条件の変更は行いません。

推奨値:

|列|推奨値|
|---|---|
|`classification`|`本命E`、`注意E`、`見送りE`、`監視候補`、`失速サンプル`|
|`status`|`monitoring`、`entered`、`take_profit`、`stop_loss`、`time_exit`、`skipped`|
|`result`|`利確`、`損切り`、`タイムアウト`、`監視中`、`見送り`|
|`decision`|`買い候補`、`紙のみ`、`見送り`、`継続監視`|

1件追加:

```bash
python3 paper_trade_log.py \
  --date 2026-06-02 \
  --code 7735 \
  --name "SCREEN" \
  --classification "注意E" \
  --status take_profit \
  --e-days-elapsed 19 \
  --score 3 \
  --weekly-ok OK \
  --middle-recovery-ok OK \
  --upside-pct -1.42 \
  --entry-price 11300 \
  --current-price 13345 \
  --target-price 12430 \
  --indicator-stop-price 10280 \
  --risk-pct 9.01 \
  --result "利確" \
  --decision "紙のみ" \
  --memo "Eから18営業日経過で新規は見送り判断。ただし翌日に利確目標を突破。E後20営業日ルールの成功サンプル。"
```

同じ`date`と`code`の行が既にある場合、通常は重複追加せず確認メッセージだけを表示します。既存行を更新する場合は`--update`を付けます。

```bash
python3 paper_trade_log.py \
  --update \
  --date 2026-06-02 \
  --code 7735 \
  --name "SCREEN" \
  --classification "期限切れ間近E" \
  --status take_profit \
  --e-days-elapsed 19 \
  --score 3 \
  --weekly-ok OK \
  --middle-recovery-ok OK \
  --upside-pct -1.42 \
  --entry-price 11300 \
  --current-price 13345 \
  --target-price 12430 \
  --indicator-stop-price 10280 \
  --risk-pct 9.01 \
  --result "利確" \
  --decision "紙のみ" \
  --memo "E初期から入っていれば成功。期限切れ間近の扱いを分析対象にする。"
```

`entry_price`がある場合は`stop_price_6pct`と`stop_price_8pct`を自動計算します。`entry_price`と`current_price`がある場合は`pnl_pct`も自動計算します。

まず20件程度ためてから、`classification`、`e_days_elapsed`、`weekly_ok`、`middle_recovery_ok`、`upside_pct`、`risk_pct`、`score`別に、利確・損切り・タイムアウト・見送り後の動きを比較します。特に「Eから何営業日目まで有効か」「リスク幅が大きい候補の失速率」「中期回復NGでも成功する条件」を確認する方針です。

## 特徴量

- 前日、5日、20日の騰落率
- 前日、5日平均、20日平均の売買代金
- 出来高急増率
- ATR%
- 5日高値、20日高値からの押し率
- 25日線、75日線からの乖離率
- 直近20日高値更新フラグ
- 過去60営業日の高値までの上昇余地

## 実データCSVの作り方

### 必要なCSVフォーマット

入力CSVは、1行を「1銘柄の1営業日」とする縦持ち形式です。1銘柄につき76営業日以上、実運用では余裕を持って120営業日以上を用意してください。

```csv
date,code,name,open,high,low,close,volume,market
2026-05-29,7203,トヨタ自動車,2800.0,2850.0,2780.0,2830.0,7000000,TSE
```

### 必須列

|列|必須|意味|注意点|
|---|---|---|---|
|`date`|必須|取引日|`YYYY-MM-DD`形式|
|`code`|必須|銘柄コード|例: `7203`。文字列として扱う|
|`name`|必須|銘柄名|CSV内で同じ銘柄コードには同じ名称を使う|
|`open`|必須|始値|正の数値|
|`high`|必須|高値|`open`、`close`以上|
|`low`|必須|安値|`open`、`close`以下|
|`close`|必須|終値|正の数値|
|`volume`|必須|出来高|正の整数|
|`market`|任意|市場情報|省略時は`TSE`。TradingView出力は`TSE:銘柄コード`へ正規化|

### CSV作成時の注意点

- 各銘柄で同じ最終取引日までデータを揃えてください。ツールは各銘柄の最終行を前日終値として扱います。
- 日足確定後に更新してください。場中の未確定データを混ぜないでください。
- 同じ`date`と`code`の重複行を入れないでください。
- 株式分割や併合をまたぐ場合は、過去との連続性を保つため調整後OHLCVを使ってください。
- 売買停止などでOHLCVが欠損した日は、そのまま投入せず、欠損行の扱いを確認してください。
- Excelで編集する場合、銘柄コードを文字列として扱ってください。
- 文字コードはUTF-8またはUTF-8 BOM付きCSVを推奨します。
- 本番ファイルとサンプルCSVを混同しないでください。

### 実データ入手候補

#### J-Quants API

本ツールの実運用には最も適しています。JPX総研が提供するAPIで、上場銘柄一覧と日足の株価四本値を取得できます。日足APIには始値、高値、安値、終値、出来高、売買代金、分割等を考慮した調整後OHLCVがあります。

全銘柄から前日売買代金上位100件を選び、必要な履歴を更新する処理を自動化しやすい方法です。将来の標準データ取得元として推奨します。
公式ドキュメントではVersion 2への移行が案内されています。取得スクリプトを実装する際は最新のVersion 2仕様を確認し、旧Version 1のサンプルURLを固定して使わないでください。

- 公式API仕様: [J-Quants API仕様](https://jpx.gitbook.io/j-quants-ja/api-reference)
- 日足四本値: [Stock Prices (OHLC)](https://jpx.gitbook.io/j-quants-en/api-reference/daily_quotes)

#### TradingViewからのエクスポート

最初の動作確認には簡単です。日足チャートで対象銘柄を開き、上部ツールバーから「チャートデータをエクスポート」を選ぶとCSVを保存できます。必要な履歴が表示されていない場合は、チャートを左へスクロールしてから出力します。

ただし、基本的に銘柄ごとの手作業です。全市場から売買代金上位100銘柄を毎日更新する用途には向きません。列名を本ツールの入力形式へ揃え、複数銘柄を1ファイルへ結合する変換作業が必要です。

- 公式ヘルプ: [TradingView: チャートデータをエクスポートするには](https://jp.tradingview.com/support/solutions/43000537255/)

#### kabuステーション

kabuステーションのチャートには、四本値データをCSVで出力する保存機能があります。口座とWindows環境があり、普段から利用している場合は手動CSV作成の候補です。

kabuステーションAPIも提供されていますが、公式には発注基盤として案内されており、利用には事前設定とプラン条件があります。本ツールは注文機能を持たないため、履歴日足の標準取得元としてはJ-Quantsを優先してください。

- 公式マニュアル: [kabuステーション チャートデータの保存方法](https://kabu.com/pdf/Eikpdf/kabustation/reference_chapter8.pdf)
- 公式案内: [kabuステーションAPI](https://kabu.com/item/kabustation_api/default.html)

#### 楽天証券 マーケットスピード

マーケットスピードは国内株式の日足チャートとランキング情報を提供しています。手動確認には利用できます。

本README作成時点で確認できた楽天証券の公開ヘルプだけでは、国内株式の日足OHLCVを本ツール向けに一括CSV出力する手順を確定できませんでした。利用する場合は、手元のバージョンで保存・コピー機能と出力列を確認してください。全銘柄の日次自動更新にはJ-Quantsを推奨します。

- 公式ヘルプ: [マーケットスピード 操作説明編](https://www.rakuten-sec.co.jp/MarketSpeed/onLineHelp/msman1.html)
- 公式ヘルプ: [ランキング情報](https://www.rakuten-sec.co.jp/MarketSpeed/onLineHelp/msman1_7_8.html)

#### yfinance等

試作や補助用途では利用できます。日本株は一般にYahoo Financeのティッカー形式、例として`7203.T`を使います。取得後に列名を本ツール用へ変換し、銘柄名と`market=TSE`を補完します。

ただし、yfinanceはYahoo Finance由来のデータへアクセスする非公式ライブラリです。欠損、分割調整、仕様変更、アクセス制限を前提に扱ってください。公式データが必要な実運用の主系統にはせず、J-Quantsとの突合や一時的な代替に限定するのが妥当です。

- ドキュメント: [yfinance Stock](https://ranaroussi.github.io/yfinance/reference/yfinance.stock.html)
- データ修復機能と注意事項: [yfinance Price Repair](https://ranaroussi.github.io/yfinance/advanced/price_repair.html)

### yfinanceで暫定実データCSVを作る

J-Quants連携前に実在する日本株で試すため、`fetch_yfinance_jp.py`を用意しています。これは暫定取得手段です。yfinanceを本番の主系統には使わないでください。

まずyfinanceを導入します。

```bash
python3 -m pip install yfinance
```

銘柄コードを省略すると、東証の大型株を中心とした既定の40銘柄を取得します。

```bash
python3 fetch_yfinance_jp.py
```

任意の銘柄を指定する場合:

```bash
python3 fetch_yfinance_jp.py --codes 7203 8306 9984 6758 8035
```

銘柄コードをファイルで管理する場合は、1行1コードまたはカンマ区切りで記載します。
空行と`#`以降のコメントは無視します。`285A`のような英字入り銘柄コードにも対応しています。

```text
7203
8306
9984
```

```bash
python3 fetch_yfinance_jp.py --codes-file data/jp_codes.txt
```

### 拡張銘柄リストで検証する

検証件数を増やすため、既定40銘柄を含む173銘柄のリスト`data/jp_codes_expanded.txt`を用意しています。半導体、AI、データセンター、防衛、重工、電力、商社、金融、ゲーム、インバウンド、海運、自動車、素材、不動産など、売買代金や値動きを確認しやすいテーマを広く含めています。

```bash
python3 fetch_yfinance_jp.py --codes-file data/jp_codes_expanded.txt --days 270 --sleep-seconds 1.0 --retry-count 3
```

取得後は`data/jp_stocks_daily_yfinance_errors.csv`を確認してください。yfinanceは非公式データのため、新規上場銘柄、英字入りコード、取得元の仕様変更などにより一部銘柄が取得できない場合があります。エラー銘柄を除いてCSVは出力されます。

一時的なアクセス制限などで取得に失敗した場合は、`--errors-only`でエラーCSVに記録された銘柄だけを再取得できます。`--resume`も付けると、既存CSVに成功データがある銘柄をスキップします。

```bash
python3 fetch_yfinance_jp.py --errors-only --sleep-seconds 2.0 --retry-count 5 --resume
```

取得済み銘柄をスキップして全リストの処理を再開する場合:

```bash
python3 fetch_yfinance_jp.py --codes-file data/jp_codes_expanded.txt --resume
```

取得処理は、銘柄ごとに`yfinance.download()`、期間指定の`Ticker(ticker).history()`、`period="1y"`指定の`Ticker(ticker).history()`の順で試します。すべて失敗した場合は`--retry-sleep-seconds`秒待って再試行します。`--retry-count 3`では、初回取得と最大3回のリトライを行います。

成功データは銘柄ごとにCSVへ追記します。`--batch-size 30`のように指定すると、30銘柄ごとに重複行を除去して中間保存します。終了時にも重複行を除去します。エラーCSVにはcode、ticker、エラーメッセージ、最後に試した取得方式、取得期間、試行回数、最後の例外を保存します。

準本命条件のウォークフォワード検証:

```bash
python3 walk_forward_stocks.py \
  --input data/jp_stocks_daily_yfinance.csv \
  --start-date 2025-12-19 \
  --end-date 2026-03-31 \
  --step-bars 5 \
  --output-dir output \
  --watchlist-size 15 \
  --rank A,B \
  --min-atr-pct 3 \
  --max-atr-pct 5 \
  --min-volume-spike 1.2 \
  --change-20d-min -10 \
  --change-20d-max 10 \
  --filter-min-upside 10 \
  --filter-max-upside 30
```

同じ条件の利確・損切りパターン比較:

```bash
python3 compare_trade_patterns.py \
  --input data/jp_stocks_daily_yfinance.csv \
  --start-date 2025-12-19 \
  --end-date 2026-03-31 \
  --step-bars 5 \
  --output-dir output \
  --watchlist-size 15 \
  --rank A,B \
  --min-atr-pct 3 \
  --max-atr-pct 5 \
  --min-volume-spike 1.2 \
  --change-20d-min -10 \
  --change-20d-max 10 \
  --filter-min-upside 10 \
  --filter-max-upside 30
```

出力:

|ファイル|内容|
|---|---|
|`data/jp_stocks_daily_yfinance.csv`|スクリーナー入力形式へ変換した実在銘柄の日足OHLCV|
|`data/jp_stocks_daily_yfinance_errors.csv`|取得失敗、または120営業日未満だった銘柄の一覧|

初期値では過去270暦日を取得します。市場休業日を除いて120営業日以上を確保しやすくするためです。変更する場合も、`--days`は180以上、`--min-bars`は120以上を指定してください。

取得後は、通常のスクリーナーへ渡せます。

```bash
python3 screen_stocks.py \
  --input data/jp_stocks_daily_yfinance.csv \
  --output-dir output \
  --watchlist-size 15
```

E強相当条件のバックテストにも同じCSVを使えます。CSVに含まれる最終日より40営業日以上前の取引日を`--as-of`へ指定してください。E強を最大20営業日待ち、その後20営業日を評価するためです。

```bash
python3 entry_backtest_stocks.py \
  --input data/jp_stocks_daily_yfinance.csv \
  --as-of YYYY-MM-DD \
  --output-dir output \
  --watchlist-size 15
```

注意:

- yfinanceは非公式データです。欠損、訂正、仕様変更、アクセス制限が起こり得ます。
- 取得失敗CSVを毎回確認してください。
- このスクリプトはデータ取得とCSV変換だけを行います。注文機能はありません。
- 本番運用の主系統は、次フェーズでJ-Quants APIへ置き換えてください。

### 最初に試す方法

少数銘柄でツールの流れを確認するだけなら、TradingViewから日足CSVをエクスポートし、表計算ソフトで本ツールの列名へ変換して結合する方法が最短です。

実際に「前日売買代金上位100銘柄」を毎日抽出する段階では、J-Quants APIへ切り替えてください。手作業で100銘柄を管理する運用は継続しません。

### 将来的な自動化

推奨する流れは次のとおりです。

1. J-Quants APIから上場銘柄一覧を取得する。
2. 前営業日の日足を全銘柄分取得し、売買代金上位100銘柄を決める。
3. 上位銘柄について120営業日以上の調整後OHLCVを取得または更新する。
4. 本ツールの入力形式へ変換し、日付付きCSVとして保存する。
5. `screen_stocks.py`を実行する。
6. `output/tradingview_watchlist.txt`をTradingViewへ登録する。
7. TradingViewの日足確定後にE強相当のエントリー条件を待つ。

データ取得処理は、注文発注処理と分離してください。本ツールの目的は候補抽出であり、自動売買ではありません。

## スコアリング

100点満点で次の観点を評価します。

|観点|配点|
|---|---:|
|流動性|20|
|ATRによる値幅|20|
|出来高増加|15|
|20日高値からの適度な押し|15|
|75日線を基準にしたトレンド|15|
|上昇余地|10|
|20日モメンタム|5|

急騰しすぎ、低流動性、低位株、ATR過大の銘柄は減点または除外します。ランクはAが75点以上、Bが60点以上、Cがそれ未満です。

## 運用上の注意

- 出力された銘柄を即時購入しないでください。
- TradingViewで日足確定後のE強相当の条件を待ってください。E弱は購入根拠にしません。
- 購入前に決算日、適時開示、業績、指数地合い、流動性、損切り幅を確認してください。
- 目標利回りや許容ドローダウンは達成を保証しません。
- 家庭用資金を投資へ回さないでください。

## 実運用前のバックテスト

任意の基準日を指定し、その時点で利用可能だった日足だけでウォッチリストを再現できます。基準日後のデータは候補抽出に使わず、事後評価だけに使います。

```bash
python3 backtest_stocks.py \
  --input sample_data/jp_stocks_daily_sample.csv \
  --as-of 2025-04-25 \
  --output-dir output \
  --watchlist-size 15 \
  --required-upside 1
```

上記は合成サンプルで結果を確認するため、必要上昇余地を`1%`へ緩和しています。実運用の初期値は`10%`です。実データでは、まず`--required-upside`を省略して検証してください。

出力:

|ファイル|内容|
|---|---|
|`output/backtest_results.csv`|候補別の5・10・20営業日後リターン、最大上昇率、最大下落率、到達フラグ|
|`output/backtest_report.md`|ランク別集計と候補別の検証結果|

バックテストでは、基準日終値で購入できたと仮定します。TradingViewのE強発生日、実際の約定価格、手数料、税金、スリッページは反映しません。

ランク別集計の定義:

- 勝率: 20営業日後リターンがプラスの銘柄比率
- 最大DD: 基準日終値から、その後20営業日中の最安値までの最大下落率
- 将来データが20営業日未満の候補: CSVへ残すが、20日集計から除外

## E強相当条件を待つバックテスト

実運用に近い検証では、スクリーナー候補を基準日終値で買いません。基準日をセットアップ日として、その後20営業日以内に日足終値がセットアップ日高値を上回った場合だけE強相当として仮想エントリーします。E弱は使いません。

```bash
python3 entry_backtest_stocks.py \
  --input sample_data/jp_stocks_daily_sample.csv \
  --as-of 2025-04-21 \
  --output-dir output \
  --watchlist-size 15 \
  --required-upside 1
```

上記は合成サンプルで結果を確認するため、必要上昇余地を`1%`へ緩和しています。本番初期値は`10%`です。

出力:

|ファイル|内容|
|---|---|
|`output/entry_backtest_results.csv`|E強発生日、仮想エントリー価格、損切り・利確目安、E強後リターン、到達フラグ|
|`output/entry_backtest_report.md`|E強発生率、ランク別集計、候補別の検証結果|

E強相当条件:

1. 基準日時点の過去データだけで候補を抽出する。
2. 基準日の高値と安値をセットアップ値として保存する。
3. その後20営業日以内に、日足終値がセットアップ日高値を上回った最初の日をE強発生日とする。
4. E強発生日の終値を仮想エントリー価格とする。
5. E強が出なかった候補は未エントリーとする。

初期設定の損切り目安は、セットアップ日安値とE強終値から`2ATR`下のうち遠い方です。利確目安はE強終値から`+10%`です。

E強後リターンはE強発生日の翌営業日から数えます。E強を待つために使った将来データは、候補スコアへ影響しません。

## E強後の利確・損切りルール検証

E強相当条件の発生後に、`+10%`利確、`-8%`損切り、20営業日タイムアウトを適用した結果を検証できます。

```bash
python3 trade_simulation_stocks.py \
  --input data/jp_stocks_daily_yfinance.csv \
  --as-of YYYY-MM-DD \
  --output-dir output \
  --watchlist-size 15
```

決済ルール:

1. E強発生日の終値で仮想エントリーする。
2. 翌営業日以降、先に`+10%`へ到達した場合は`take_profit`で決済する。
3. 先に`-8%`へ到達した場合は`stop_loss`で決済する。
4. 20営業日以内にどちらにも到達しない場合は、20営業日後終値で`time_exit`とする。

日足OHLCVでは、同じ日に利確線と損切り線へ到達した場合の先後が分かりません。初期値は保守的に`stop_loss`優先です。変更する場合は`--same-day-policy take_profit`を指定します。

出力:

|ファイル|内容|
|---|---|
|`output/trade_simulation_results.csv`|銘柄別のE強、利確・損切り先到達、決済価格、損益、保有日数|
|`output/trade_simulation_report.md`|ランク別の勝率、平均損益、平均保有日数、利確率、損切り率、タイムアウト率、最大DD|

追加フィルタ:

```bash
# Aランクだけ
python3 trade_simulation_stocks.py ... --rank A

# Bランクだけ
python3 trade_simulation_stocks.py ... --rank B

# AランクまたはBランク
python3 trade_simulation_stocks.py ... --rank A,B

# ATR%が3%以上
python3 trade_simulation_stocks.py ... --min-atr-pct 3

# ATR%が5%以上、出来高急増率が1.0以上
python3 trade_simulation_stocks.py ... --min-atr-pct 5 --min-volume-spike 1.0

# 20日騰落率が-20%〜+10%、上値余地が15%以上
python3 trade_simulation_stocks.py ... --change-20d-min -20 --change-20d-max 10 --filter-min-upside 15
```

フィルタは基準日時点の特徴量だけで判定します。これは注文機能ではなく、E強後のルール検証機能です。

## 複数基準日のウォークフォワード検証

単一基準日では取引件数が少ないため、指定期間内の基準日を5営業日または10営業日ごとに生成し、E強後の利確・損切りルールを一括検証できます。

```bash
python3 walk_forward_stocks.py \
  --input data/jp_stocks_daily_yfinance.csv \
  --start-date 2026-01-05 \
  --end-date 2026-03-31 \
  --step-bars 5 \
  --output-dir output \
  --watchlist-size 15
```

出力:

|ファイル|内容|
|---|---|
|`output/walk_forward_results.csv`|各基準日で抽出した候補、E強、決済、損益を結合したCSV|
|`output/walk_forward_report.md`|全体、ランク別、特徴量帯別、銘柄別の集計レポート|

集計項目:

- 総候補数、E強発生数、完了取引数
- 勝率、平均損益、中央損益
- 利確到達率、損切り到達率、タイムアウト率
- 平均保有日数、最大DD
- ランク別、ATR%別、出来高急増率別、20日騰落率別、上値余地別、銘柄別の成績

各基準日の候補抽出と追加フィルタには、その基準日以前のOHLCVだけを使用します。同一銘柄が複数の基準日で候補になる場合、それぞれ独立した検証行として集計します。

`trade_simulation_stocks.py`と同じ追加フィルタを使用できます。

```bash
python3 walk_forward_stocks.py \
  --input data/jp_stocks_daily_yfinance.csv \
  --start-date 2026-01-05 \
  --end-date 2026-03-31 \
  --step-bars 10 \
  --rank B \
  --min-atr-pct 3 \
  --min-volume-spike 1.0 \
  --change-20d-min -20 \
  --change-20d-max 10 \
  --filter-min-upside 15
```

上限フィルタも指定できます。

```bash
python3 walk_forward_stocks.py ... --min-atr-pct 3 --max-atr-pct 5 --filter-min-upside 15 --filter-max-upside 30
```

## 利確・損切りパターン比較

指定フィルタを固定し、複数の利確・損切りパターンを同じウォークフォワード期間で比較できます。

```bash
python3 compare_trade_patterns.py \
  --input data/jp_stocks_daily_yfinance.csv \
  --start-date 2025-12-19 \
  --end-date 2026-03-31 \
  --step-bars 5 \
  --rank A,B \
  --min-atr-pct 3 \
  --max-atr-pct 5 \
  --min-volume-spike 1.5 \
  --change-20d-min 0 \
  --change-20d-max 10 \
  --filter-min-upside 15 \
  --filter-max-upside 30
```

比較するパターン:

- 利確`+8%`、損切り`-6%`
- 利確`+10%`、損切り`-6%`
- 利確`+10%`、損切り`-8%`
- 利確`+12%`、損切り`-8%`
- 利確`+15%`、損切り`-8%`

出力:

|ファイル|内容|
|---|---|
|`output/trade_pattern_comparison.csv`|パターン別の完了取引数、勝率、平均・中央損益、到達率、最大DD、平均保有日数|
|`output/trade_pattern_comparison_report.md`|比較表と、平均損益が最大だったパターン|

比較レポートの最良判定は平均損益を基準にします。取引件数が少ない場合は結論を急がず、最大DD、中央値、期間依存性も確認してください。

## テスト

```bash
python3 -m pytest
```
