# 毎朝9時のブログ→X配信

2026年12月31日21時44分JSTに稼働開始しました。`x-buffer.json` の
`enabled` と `legacy_x_writers_paused` はともに true です。
本人によるX連携・Secret保存後、Buffer接続、無料枠相当の上限（3チャンネル・予約10件）、
既存Xの全3投稿、旧配信の予約・処理中・承認待ち0件を確認し、旧土曜X配信と補完を停止しました。
1月1日・2日・3日の各09:00 JSTをBufferに予約済みです。1月1日は入管記事、
1月2日は承認済み原稿の建設業許可更新記事、1月3日は相談準備記事です。
実投稿はまだ未確認です。2027年1月1日09:15 JSTに初回確認を設定しました。
実行記録：https://github.com/mlb14767/kanai-office-public-blog/actions/runs/52966829737

## 初期登録手順（2026年12月31日・完了済み）

1. https://buffer.com/ で Free アカウントを作成し、メール認証を完了。
   Channels → Connect Channel → X から **@moneywelloffice** を連携。
   有料プラン・有料トライアル・カード登録は不要です。
2. https://publish.buffer.com/settings/api を開き、Personal Access → Keys → New Key。
   名前は `Kanai GitHub daily X`、権限は `accountRead`・`postsRead`・`postsWrite`、
   有効期間は1年を選択して Generate API Key。Copyでコピーします。
3. https://github.com/mlb14767/kanai-office-public-blog/settings/secrets/actions を開き、
   New repository secret を押します。Nameを **BUFFER_API_KEY**、Secretをコピーしたキーにして保存。
   キーをチャット、記事、通常のGitHubファイルに貼り付けないでください。
4. 担当アシスタントに「BufferのX連携とGitHubのSecret保存が完了」と伝えてください。
   キーそのものやパスワードを送る必要はありません。

Bufferの投稿スケジュールを手入力する必要はありません。プログラムが日本時間9時を
UTCに換算して日時指定予約します。Bufferの画面上のタイムゾーンはTokyoにすると確認が容易です。
Xチャンネルのキューは一時停止しないでください。

## 接続試験・切替手順（1〜3は完了、実投稿は配信後に確認）

1. Actions → `Blog X daily (Buffer)` → Run workflow → `check`。
   API接続、対象がXの `moneywelloffice` 一つであること、キューの有効性、
   既存予約・送信済み・未投稿記事・9時の予定・文字数を確認します。投稿は行いません。
   無料プランも本人画面で確認します。
2. Upload-Postの全履歴、予約、処理中と旧タスクの実行状態を再照合。
   手動投稿を含む未照合の投稿があれば照合完了まで有効化しません。
   旧Xの `研究所のX週次配信` と `土曜X配信の確認・補完` を停止。
   進行中の旧送信がないことを確かめ、1月2日の総合確認・異常監視を
   Buffer経路の確認に更新し、Upload-Post経由のX補完投稿を行わないようにします。
   Instagramの投稿は維持します。
3. `automation/x-buffer.json` の2つのフラグを true に変更。
   Run workflow → `sync` を1回実行し、未来の09:00予約を作ります。
   Buffer側の予約とGitHubの `dispatch/<slug>-x.json` を照合します。
4. `sync` を再実行し、同一記事・同一日への追加予約がないことを確認。
5. 最初の09:00公開後、Bufferの `sent` と実際のX投稿URL・本文を確認し、
   dispatchが `published` になったことを確認。初回投稿URLを金井様に報告します。
   予約成功・API接続成功だけでは「実投稿確認済み」と報告しません。

## 動作

- GitHub標準Linuxランナーを公開リポジトリで使用。追加の有料AIやX API契約は不要。
- 毎日06:17・12:17 JSTに予約補充と結果照合。公開はBufferが09:00 JSTに実行。
- 先の3日分を日時指定で予約。新着・未投稿記事がない日は投稿せず、架空の更新を作りません。
- 通常は記事タイトル、入る場合は要約の完結した1文、記事URLを掲載。
  原稿は公開済みブログから作り、記事本文・出典は変更しません。
- 優先指定の入管記事を優先し、その後は未配信の古い記事から。
  2027年1月2日に間に合う場合は建設業許可更新記事の承認済み原稿を一字も変えず優先。
- W点記事と労働条件通知書記事は既存投稿済み台帳で除外。
  取り下げ済みの建設機械記事も除外。
- 同一slugは原則1回だけ配信。本文の軽微な変更だけでは再投稿しません。
  既配信記事の実質改訂の再告知は、別途明示的に原稿・配信履歴を確認して扱います。
- GitHubの原子的な台帳作成、Actionsの同時実行制御、Buffer履歴照合で重複を防止。
- 送信結果不明は再送しません。予約受理後の通信断は履歴照合で回復。
  確定エラーは既存Buffer投稿を確認・修正し、別の新規投稿を自動作成しません。
- `check` は読み取りのみ。`plan` はローカルデータだけの模擬確認。
- APIキー期限前にBufferの通知を確認し、GitHub Secretを更新してください。
- GitHubの定期実行は遅延する場合があります。公開リポジトリは60日間活動がないと
  定期実行が停止するため、長期間新規記事も台帳更新もない場合はActionsを確認。
  API仕様・無料枠変更、接続失効、予約失敗は要対応です。課金やプラン変更は自動実行しません。

## 出典

- Buffer APIキー：https://support.buffer.com/en-us/articles/how-to-create-your-buffer-api-key-ShIgYVwM6j
- Buffer予約API：https://developers.buffer.com/guides/posts-and-scheduling.html
- Buffer無料プラン：https://buffer.com/pricing
- GitHub Actions無料条件：https://docs.github.com/en/actions/concepts/billing-and-usage
- GitHub定期実行の制約：https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule

2026年12月31日作成。接続・実予約・実投稿の結果はActionsとdispatchの実際の記録で確認します。
