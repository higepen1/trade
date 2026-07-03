# Easy Trend Bot Slack日次通知セットアップ

## 1. 概要

`run_easy_trend_daily_and_notify.py` は、Easy Trend Bot v2 / Trend Aggressive Modeの日次処理を実行し、Slack Incoming Webhookへ日次レポートを通知します。

対象銘柄がない日も、必ず「今日買ってよい銘柄なし」としてレポートを作成します。

## 2. Slack Webhook設定

Slack Incoming Webhook URLはコードに直書きしません。

プロジェクト直下に `.env` を作成し、以下を設定します。

```bash
SLACK_WEBHOOK_URL=<Slack Incoming Webhook URL>
```

`.env` は `.gitignore` に追加済みです。Webhook URLをログや標準出力へ表示しないでください。

Webhook未設定の場合、Slack通知はスキップされ、ローカルレポートとログだけが作成されます。

## 3. 手動実行

通常実行:

```bash
python3 run_easy_trend_daily_and_notify.py
```

既存出力を使ってSlack本文だけ確認する場合:

```bash
python3 run_easy_trend_daily_and_notify.py --skip-run --no-slack
```

出力:

```text
output/daily_slack_report_YYYY-MM-DD.md
output/daily_slack_report_YYYY-MM-DD.json
logs/easy_trend_daily.log
```

## 4. shellラッパー

以下を実行します。

```bash
/bin/bash scripts/run_easy_trend_daily.sh
```

このスクリプトは以下を行います。

- プロジェクトディレクトリへ移動
- `.env` があれば読み込み
- `.venv` または `venv` があれば有効化
- `run_easy_trend_daily_and_notify.py` を実行
- `logs/easy_trend_daily.log` にログ出力

## 5. cron設定例

平日17:00に実行:

```cron
0 17 * * 1-5 cd /Users/hanamizuki/Documents/06_趣味/trade && /bin/bash scripts/run_easy_trend_daily.sh >> logs/easy_trend_daily.log 2>&1
```

cronへ登録:

```bash
crontab -e
```

## 6. launchd設定例

Macではcronよりlaunchdの方が安定します。

plist例は以下にあります。

```text
docs/com.easytrend.daily.plist.example
```

設置例:

```bash
cp docs/com.easytrend.daily.plist.example ~/Library/LaunchAgents/com.easytrend.daily.plist
launchctl unload ~/Library/LaunchAgents/com.easytrend.daily.plist 2>/dev/null || true
launchctl load ~/Library/LaunchAgents/com.easytrend.daily.plist
```

実行状態確認:

```bash
launchctl list | grep easytrend
```

手動起動:

```bash
launchctl start com.easytrend.daily
```

### Documents配下でOperation not permittedになる場合

このプロジェクトは `~/Documents/06_趣味/trade` 配下にあるため、macOSのプライバシー制御によりLaunchAgentからのアクセスが拒否される場合があります。

症状:

```text
/bin/bash: .../scripts/run_easy_trend_daily.sh: Operation not permitted
```

#### 対応A: フルディスクアクセスを付与して解決する

まず、現在の配置のまま動かす場合は、LaunchAgentから呼ばれる実行ファイルにフルディスクアクセスを付与します。

1. システム設定を開く
2. `プライバシーとセキュリティ` > `フルディスクアクセス` を開く
3. `ターミナル` を追加して許可する
4. `/bin/bash` を追加して許可する
5. `which python3` で表示されるPython実行ファイルを追加して許可する
6. iTerm2など別のターミナルアプリを使っている場合は、そのアプリも追加して許可する

Python実行ファイルの確認:

```bash
which python3
```

権限付与後、LaunchAgentを再登録して手動起動します。

```bash
launchctl unload ~/Library/LaunchAgents/com.easytrend.daily.plist 2>/dev/null || true
launchctl load ~/Library/LaunchAgents/com.easytrend.daily.plist
launchctl start com.easytrend.daily
```

ログ確認:

```bash
tail -n 100 logs/easy_trend_daily.log
tail -n 100 logs/easy_trend_daily.err.log
tail -n 100 logs/launchd_easy_trend_daily.out.log
```

plistの構文と登録状態も確認します。

```bash
plutil -lint ~/Library/LaunchAgents/com.easytrend.daily.plist
launchctl list | grep easytrend
```

#### 対応B: Documents外へ移して安定運用する

Documents配下のTCC権限問題を避けるには、プロジェクトを `~/Projects/trade` へ移します。この方法が最も安定しやすいです。

移動例:

```bash
mkdir -p ~/Projects
mv ~/Documents/06_趣味/trade ~/Projects/trade
```

移動後に修正する場所:

- `~/Library/LaunchAgents/com.easytrend.daily.plist` のパス
- `scripts/run_easy_trend_daily.sh` の `PROJECT_DIR`
- 必要なら `docs/com.easytrend.daily.plist.example` のパス

`scripts/run_easy_trend_daily.sh` は以下のように変更します。

```bash
PROJECT_DIR="/Users/hanamizuki/Projects/trade"
```

`~/Library/LaunchAgents/com.easytrend.daily.plist` の `ProgramArguments`、`StandardOutPath`、`StandardErrorPath` も移動先へ合わせます。

```xml
<string>/bin/bash "/Users/hanamizuki/Projects/trade/scripts/run_easy_trend_daily.sh"</string>
<string>/Users/hanamizuki/Projects/trade/logs/launchd_easy_trend_daily.out.log</string>
<string>/Users/hanamizuki/Projects/trade/logs/easy_trend_daily.err.log</string>
```

`.env` が移動先に存在することを確認します。移動した場合はディレクトリごと移るため、通常はそのまま存在します。

```bash
test -f ~/Projects/trade/.env && echo ".env OK"
mkdir -p ~/Projects/trade/logs ~/Projects/trade/output
```

再登録:

```bash
launchctl unload ~/Library/LaunchAgents/com.easytrend.daily.plist 2>/dev/null || true
launchctl load ~/Library/LaunchAgents/com.easytrend.daily.plist
launchctl start com.easytrend.daily
```

ログ確認:

```bash
tail -n 100 ~/Projects/trade/logs/easy_trend_daily.log
tail -n 100 ~/Projects/trade/logs/easy_trend_daily.err.log
tail -n 100 ~/Projects/trade/logs/launchd_easy_trend_daily.out.log
```

確認ポイント:

- `plutil -lint` がOK
- `launchctl list | grep easytrend` で登録確認できる
- `launchctl start com.easytrend.daily` で手動起動できる
- Slack通知が届く
- `logs/easy_trend_daily.log` に実行ログが残る
- Slack Webhook URLがログに出ない

## 7. テスト手順

### 7.1 Webhook未設定で手動実行

```bash
unset SLACK_WEBHOOK_URL
python3 run_easy_trend_daily_and_notify.py --skip-run
```

期待結果:

- Slack通知はスキップ
- `output/daily_slack_report_YYYY-MM-DD.md` が作成される
- `output/daily_slack_report_YYYY-MM-DD.json` が作成される
- ログに `SLACK_WEBHOOK_URL未設定` が出る

### 7.2 Webhook設定済みで手動実行

```bash
export SLACK_WEBHOOK_URL="<Slack Incoming Webhook URL>"
python3 run_easy_trend_daily_and_notify.py --skip-run
```

期待結果:

- Slackに日次レポートが投稿される
- Webhook URLはログに表示されない

### 7.3 候補なしの日

期待結果:

- Slackに「今日買ってよい銘柄なし」と通知される
- 主役級銘柄ウォッチは表示される

### 7.4 候補ありの日

期待結果:

- Slackに買い候補、監視候補、主役級ウォッチが表示される
- 買い候補には現在値、損切りライン、利確ライン、最大損失別株数がJSONへ保存される

### 7.5 エラー時

期待結果:

- Slack Webhook設定済みならエラー通知が投稿される
- Webhook未設定なら標準出力と `logs/easy_trend_daily.log` にエラーが出る

## 8. 注意

- 100株固定は禁止
- Slack Webhook URLをコードへ書かない
- `.env` をGit管理しない
- Webhook URLをprintしない
- 土日祝に実行された場合でも、データ最新日が更新されていなければ「市場休場またはデータ未更新」として扱う
