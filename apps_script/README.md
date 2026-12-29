# プレビューの承認ボタン（Apps Script）

プレビューページの下に付いてくる「承認する」「保留にする」ボタンを押すと、
シートのステータス（G列）が「承認済み」「保留」に変わる。その受け口が `approval.gs`。

「修正を頼む」に指示を書いて送ると、ステータスが「修正依頼」になり、指示の文が「修正依頼」タブに残る。
同時に GitHub Actions（`.github/workflows/revise.yml`）が動き、Claude Code がいつもの修正の手順
（content.json → create_post.py → 目視 → review_post.py --revision）で直す。
終わると「修正済み（確認待ち）」にして、LINE で2人（しゅんすけさん・MIKIさん）に知らせる。
LINE のリンクは、一覧ページのその投稿の画面を開く（`revise_job.py` の `list_url`）。
指示があいまいなときは直さずに、LINE で確認を返す（`revise_job.py ask`）。

- 書き換えるのは G列だけ（A〜H の決まりは変わらない）
- 「投稿済み」「エラー：…」の行と、投稿日時を過ぎた行は変えない
- 合言葉（`APPROVAL_KEY`）が合わない呼び出しは何もしない
- 「保留」は `post_scheduler.py` が投稿しない（投稿するのは「承認済み」「未投稿」だけ）

## 投稿の一覧ページ（`docs/posts/index.html`）

`https://spikesukeshun.github.io/miki-instagram/posts/` で、これからの投稿を1ページで見渡して、
承認・保留・修正依頼までできる。シートは記録として残り、ふだんは開かなくてよい。

- ページには投稿の中身も合言葉も書かない。合言葉を知っている端末だけが `approval.gs`（`action=list`）から読む
- 合言葉は、プレビューページを一度開いた端末ならそのまま使える。初めての端末では `#k=合言葉` を付けて開く
- 覚えた合言葉は URL から消す。ホーム画面に追加するときだけ、一覧の一番下の「ホーム画面に追加する」を押してから
  共有ボタンで追加する（アイコンは Safari と保存場所が別のため）。URL の合言葉が引き継がれず、アイコンを開いたときに
  合言葉を聞かれたら、コピーされている合言葉（またはシートのプレビューURL）を貼り付ける
- 出るのは「これからの投稿」と「予定を過ぎたのに投稿されていない投稿（14日分）」。投稿済みは出ない
- 開いたあとに中身（画像・本文・ハッシュタグ）が直されたら、「承認する」を押しても承認せず、新しい内容を出す
- 全部の画像が表示されるまで「承認する」は押せない
- 「修正を頼む」は、直したい所をタップで選ぶと依頼文ができる（`docs/posts/revise.js`）。選択肢は過去の依頼に多かったものに合わせている。
  画像の文は main の `content_*.json` から読む。読めないとき（ファイルが無い・シートのキャプションと合わない）は「補足」に書いてもらう
- 「素材」タブには、Drive の写真・動画と使った投稿が出る（`docs/posts/materials.js`）。下の「素材の台帳」を読む
- 日時の変更はできない（シートで行う）
- ウェブアプリのURLはページに直接書いてある。URL を変えたら、ここも直す

## 素材の台帳（シートの隠しタブ「素材」）

`materials.py` が、Drive の素材・縮小画像・使った投稿をまとめる。毎朝と、main の `content_*.json` が変わったときに
GitHub Actions（`.github/workflows/materials_sync.yml`）が動く。急ぐときは Actions の画面から手で動かす。

- お客様の写真が入るので、縮小画像は公開リポジトリにもページにも置かない。`approval.gs` が合言葉を確かめて渡す
- G列（使用NG）は一覧ページから変える。使用NGの写真を使うと `create_post.py` が止まる
- 使った投稿は `content_*.json` から数える。記録が残っていない昔の投稿は出ない
- 台帳の行は並べ替えたり消したりしない（同時に付けた使用NGの印がずれるため）。Drive から消えた写真の行は空になる
- 同じフォルダに同じ名前の別の写真があると、名前で区別できないので差し替えには選べない（Drive で名前を変えると選べる）

## 仕組み

1. `register_post.py` は、`APPROVAL_WEBAPP_URL` と `APPROVAL_KEY` が両方あるときだけボタン付きのページを作る
2. ページには送り先のURLだけを書く。**合言葉はページに書かない**（GitHub Pages は誰でも開けるため）
3. 合言葉はシートH列のURLの `#k=...` にだけ付ける。`#` 以降はサーバーに送られず、ページの中だけで読まれる。
   一度開いた端末は合言葉を覚えるので、`#k=` の無いURLで開いてもボタンが出る
4. 合言葉を知らない人がページを開いても、ボタンは出ない（見るだけのページになる）

## 最初に1回だけやること（Google にログインした状態で）

1. 投稿管理のスプレッドシートを開き、「拡張機能」→「Apps Script」
2. `approval.gs` の中身を貼り付けて保存
3. 左の歯車「プロジェクトの設定」
   - タイムゾーンを「(GMT+09:00) 日本標準時 - 東京」にする
   - 「スクリプト プロパティ」に `APPROVAL_KEY` を追加する。値は推測されにくい長い文字列
     （例: ターミナルで `/usr/bin/python3 -c "import secrets; print(secrets.token_urlsafe(24))"`）
4. 右上の「デプロイ」→「新しいデプロイ」→ 種類「ウェブアプリ」
   - 次のユーザーとして実行: **自分**
   - アクセスできるユーザー: **全員**（ログインなしでボタンを押せるようにするため。合言葉で守る）
   - 「デプロイ」→ アクセスを承認 → 表示された「ウェブアプリのURL」（`https://script.google.com/macros/s/.../exec`）を控える
5. `~/.zshrc` に2行を足す（値は自分で入れる。チャットやコミットに貼らない）

   ```
   export APPROVAL_WEBAPP_URL='（4で控えたURL）'
   export APPROVAL_KEY='（3で決めた合言葉）'
   ```

6. 登録済みの投稿のページにもボタンを付ける

   ```
   /usr/bin/python3 refresh_preview.py --from 2026/12/21
   ```

## 「修正を頼む」を使うための準備（1回だけ）

1. GitHub の Secrets（リポジトリの Settings → Secrets and variables → Actions）に4つ入れる
   - `CLAUDE_CODE_OAUTH_TOKEN` … ターミナルで `claude setup-token` を実行して出る値（Claude の契約で動く）
   - `APPROVAL_WEBAPP_URL` / `APPROVAL_KEY` … `~/.zshrc` と同じ値（直したプレビューにもボタンを付けるため）
   - 値はチャットやコミットに貼らない。`gh secret set 名前` で入れると画面に出ない
2. GitHub で「Fine-grained personal access token」を作る
   - Repository access: このリポジトリだけ / Permissions: **Actions = Read and write** だけ
3. Apps Script の「プロジェクトの設定」→ スクリプト プロパティに `GITHUB_DISPATCH_TOKEN` として2の鍵を入れる
4. `approval.gs` を貼り直して、下の「`approval.gs` を直したとき」の手順で新バージョンにする
   （外へ通信する許可が増えるので、アクセスの承認がもう一度出る）

- 依頼の中身は合図に載せない。公開リポジトリの実行記録に残さないため、ワークフローが「修正依頼」タブを読みに行く
- 同時に2本は動かない。続けて送った依頼は、前の分が終わってからまとめて直す
- 直している間（「修正依頼」の間）は「承認する」を押せない。直す前の内容が投稿されるのを防ぐため
- 途中で止まったときは「修正依頼」のまま（自動では投稿されない）にして、LINE で知らせる
- 試すときは、リポジトリの変数（Settings → Secrets and variables → Actions → Variables）に
  `REVISE_TEST_SHUNSUKE_ONLY` = `true` を入れると、LINE がしゅんすけさんにだけ届く。終わったら消す

## 合言葉を変えたいとき

スクリプト プロパティと `~/.zshrc` と GitHub の Secrets の `APPROVAL_KEY` を3か所とも変えて、6 をやり直す。
古い合言葉の付いたURLは使えなくなる（ボタンを押すと「合言葉が違います」と出る）。

## `approval.gs` を直したとき

「デプロイ」→「デプロイを管理」→ 鉛筆 → バージョン「新バージョン」→「デプロイ」。
URL は変わらない（「新しいデプロイ」を作ると URL が変わるので、`~/.zshrc` も直すことになる）。

## 鍵の期限（1年）と更新

「修正を頼む」に使う2つの鍵は1年で切れる。ブラウザでのログインと承認が要るので、自動では更新できない。
期限の30日前から毎週月曜に、しゅんすけさんの LINE へお知らせが届く（`.github/workflows/token_reminder.yml`）。
期限の日付はリポジトリの変数 `EXPIRY_CLAUDE_TOKEN` / `EXPIRY_DISPATCH_TOKEN`（YYYY-MM-DD）に置く。

- Claude の合言葉（`CLAUDE_CODE_OAUTH_TOKEN`）：**Mac の「ターミナル」アプリで**（チャットの入力欄ではなく）
  `claude setup-token` → 表示は2行に分かれるので2行ともコピー →
  `pbpaste | tr -d '[:space:]' | env -u GITHUB_TOKEN gh secret set CLAUDE_CODE_OAUTH_TOKEN --repo spikesukeshun/miki-instagram`
- GitHub の合図用の鍵（`GITHUB_DISPATCH_TOKEN`）：GitHub の Fine-grained tokens で `miki-revise-dispatch` を「Regenerate」→
  Apps Script のスクリプト プロパティを編集して値を差し替える（公開のやり直しは要らない）
- 更新したら変数の日付も書き換える：`env -u GITHUB_TOKEN gh variable set EXPIRY_CLAUDE_TOKEN --body 2028-12-20 --repo spikesukeshun/miki-instagram`
- 切れたときの症状：Claude の合言葉 → 修正が「失敗」になり失敗の LINE が届く。GitHub の鍵 → 「修正依頼」タブに「送信失敗」と出て、
  プレビューに「自動の修正を始められませんでした」と出る（LINE は届かない）
