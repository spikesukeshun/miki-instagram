# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

**このファイルは索引です。** 絶対ルールと実行フローだけを持ち、判断基準の詳細は下記に置いている。
同じルールを2か所に書かないこと（三重管理でルールが迷子になった経緯は `rules/incidents.md`）。

## このリポジトリの読み方

| いつ読むか | ファイル |
|---|---|
| 投稿の文章を書く前（**毎回**）| `SKILL.md` — MIKIの文体・ブランドトーン・§14 に内容ルールの正 |
| content.json を書く前（**毎回**）| `rules/content-schema.md` — 全フィールド仕様・スライド型6種 |
| デザインやレイアウトを触る時 | `rules/carousel-design.md` — 案A（2分割）と案B（全面写真）の仕様、戻してはいけない実装 |
| リールを配信する時 | `rules/reels.md` — 手動投稿の理由と `deliver_reel.py` の手順 |
| ルールを変える時・同じ症状が再発した時 | `rules/incidents.md` — 過去の事故記録とインサイト戦略 |
| Threads の投稿を作る・実験を触る時（**毎回**）| `rules/threads.md` — Threads 1か月実験の生成ルール・手順・API設定（Instagram の流れとは独立）|

## プロジェクト概要

エステ・リラクゼーションサロンのInstagram投稿を自動化し、フォロワーから直接予約が入るようにするツール。

- **ビジネス**: エステ・リラクゼーションサロン（Instagramプロアカウント / Meta Graph API利用可）
- **最終目標**: 投稿の自動スケジューリングにより、予約導線（DM・予約リンク）への流入を増やす
- **アクセストークン**: 長期トークン（60日）。期限切れに注意
- **予約導線**: キャプションに予約リンクを書く方法が審査不要で確実

## 技術スタック・主要ファイル

Python 3.11+ / Meta Graph API / Google Sheets（gspread）/ Google Drive（背景画像）/ Pillow。
定時実行は **GitHub Actions**（`.github/workflows/post.yml`）。環境変数は `.env`（`.env.example` 参照）。

| ファイル | 役割 |
|---|---|
| `create_post.py` | 投稿生成の本体。背景解決・画像生成・シート登録まで |
| `generate_carousel.py` | カルーセル画像の描画 |
| `review_post.py` | content.json の機械校閲（**省略不可**）|
| `post_scheduler.py` | 定時投稿・手動リールの公開確認・プレビュー削除 |
| `register_post.py` | スプレッドシート書き込み（A:H 固定）|
| `check_repo_sync.py` | ローカルが origin/main から遅れていないか検出 |
| `check_week_slots.py` | 週の空き枠判定（作成済みの投稿を二重に作らない）|
| `content_baseline.py` | 校閲を通った前回版と、修正の記録（どこを直したか）の保存 |
| `get_recent_insights.py` / `insight_report.py` | インサイト取得・全期間集計 |
| `preview_drive_images.py` | Drive候補をコンタクトシート化して目視確認 |
| `deliver_reel.py` | リールをLINE配信（手動投稿用）|
| `refresh_preview.py` | 登録済みの投稿のプレビューページを作り直す（画像はそのまま）|
| `revise_job.py` | プレビューの「修正を頼む」から届いた依頼の受け取り・完了・確認のLINE通知（`revise.yml` から使う）|
| `token_reminder.py` | 「修正を頼む」の鍵の期限が近いと LINE で知らせる（`token_reminder.yml` から毎週）|
| `apps_script/` | プレビューの「承認する」「保留にする」ボタンの受け口（Apps Script・設定手順は README）|
| `docs/posts/index.html` | 投稿の一覧ページ。一覧から承認・保留・修正依頼（説明は `apps_script/README.md`）|
| `materials.py` | 素材の台帳（シートの隠しタブ「素材」）を作る。一覧ページの「素材」タブと使用NGの元（説明は `apps_script/README.md`）|
| `preview_drive_videos.py` | Drive「動画」のコマをシート化して目視確認（案B・flipbook の題材選び）|
| `video_frames.py` | 動画から等間隔のコマを切り出す（ffmpeg）|

## 絶対ルール（毎回・例外なし）

判断に迷ったら `SKILL.md` §14 を読む。ここは「これだけは絶対」の要約。

- **サロン名を書かない。** キャプション・スライド・ハッシュタグのいずれにも
  「AMRTA」「AMRTA六本木」を出さない（MIKI個人への予約導線を優先するため）
- **スライド枚数は `post_style` で決まる**（content.json のトップレベル・省略時 `standard`）。
  上限の正は `review_post.py` の `POST_STYLE_MAX_SLIDES` で、`create_post.py` が
  画像を作る前に例外で止める。**枚数をここに書き写さない**
  （**Graph API のカルーセルは10枚が上限**。これは外部仕様なので記載する）
- **末尾2枚（`slide8.jpg` / `slide7.jpg`）はコードが自動追加するので content.json に書かない。**
  ただし自動追加されるのは `standard` のときだけ。`flipbook` / `phrase` / `mosaic` では付かないので、
  **最後のスライドを `cta` 型にする**（CTAが唯一の予約導線になる）
- **背景は Drive のサロン実写。既定は `bg_strategy: "edit"`。**
  `generate`（AI生成）は原則禁止。使う場合は `bg_generate_reason` に理由を書く
- **`reuse` / `edit` は `reuse_source="drive"` / `reuse_theme` / `reuse_filename` の3点セット必須。**
  `reuse_theme` は `menu` / `bridal` / `lifestyle` のみ（`reward` は0枚で使用不可）。
  1つでも欠けると `create_post.py` が足りないフィールド名を挙げて停止する
  （`reuse_index` で0番目の画像を黙って使う経路は 2026-08-09 に削除済み）
- **「Driveに使える写真が無い」と判断する前に必ず目視する** → `preview_drive_images.py`。
  なお Drive「施術・メニュー紹介」の**「参考N」画像は例外扱いで全て使用可**
  （サロン名・人物・施術シーンが写っていてもよい。ユーザーが選定した公式素材のため）
- **トップレベル `bg_prompt` を必ず書く**（小文字の `no people` 込み）。**ピンク系を指定しない**
  （white / beige / cream / gold / warm tone を使う）。実際に使われるプロンプトが
  省略・ピンク・`no people` 抜けなら `create_post.py` が停止する
  （`soft pink` のデフォルトは 2026-08-09 に廃止）
- **スライド本文（text/body）の一人称は「私」。** MIKIはタイトルのみ
- **CTAスライドのタイトルは固定文言**（修正依頼でも変更しない）：
  `MIKI指名 Instagram限定20%OFF\n（VIPコースのみ）`
- **CTAスライドの `subtitle` も固定文言**（修正依頼でも変更しない）。
  正は `review_post.py` の `CTA_REQUIRED_SUBTITLE`、文面は `rules/content-schema.md`
- **20%OFF はギフトチケット・ペアコースには使えない**（2026-10-30〜）。文言の正は
  `review_post.py` の `CTA_DISCOUNT_EXCLUSION`。CTAスライドはタイトルの直下にコードが自動で描くので
  content.json には書かない。**キャプションは CTA 行の次の行に書く**。料金・コース紹介のスライドで
  20%OFF に触れたら同じスライドにも書く（どちらも `review_post.py` が停止させる）。LP も同じ扱い
- **LP誘導を毎回入れる。** キャプション本文と CTAスライドの `subtitle` の両方に
  「プロフィール」＋「リンク」を含める（`review_post.py` の `check_lp_guidance()` が停止させる）
- **過去に使った画像は同じ `focus_y` で切る。** `python3 image_positions.py "<ファイル名>"` で
  履歴を引いてから決める（`check_image_positions()` が停止させる）
- **キャプション**: 1〜2行目に主要キーワードの導入文（毎回固有の一文）→ 空行 → 3行目から
  「MIKIです。」／1000〜1500文字／絵文字3〜5個／`——` と英字の混入禁止／末尾に必ずCTA
  （CTA 行の次の行に 20%OFF の対象外の注記）
- **`alt_text` は文章で書く**（キーワード羅列はNG）
- **スプレッドシートは A〜H の8列固定。I列以降を使わない**

## 新規投稿のフロー

「スケジュールを組んで」「次の投稿を作って」と言われたら、**この順番どおりに実行する**。

```bash
# 0. コード同期チェック（省略不可）
#    ローカルが origin/main から遅れていると、確定済みルールが巻き戻る
python3 check_repo_sync.py

# 1. 直近インサイトの取得（省略不可・content.json 作成より先）
#    テーマ別平均いいね／戦略ヒントを次回のテーマ選定に反映する
python3 get_recent_insights.py

# 2. 空き枠の確認（先の分まで作成済みのことが多い）
python3 check_week_slots.py
```

3. **`SKILL.md` と `rules/content-schema.md` を読んでから** content.json を書く（**省略不可**）。
   `trial`（この投稿で試すこと・1つ）は、最新の振り返りの「次に試すこと」から選ぶ（仕様は content-schema.md）
4. 画像生成とシート登録：

```bash
python create_post.py --content-file content_2026-09-04-2200.json
```

**投稿日時とメニュー種別は content.json の `post_datetime` / `menu` から決まる。**
決められない場合は `PostTargetUnresolved` で停止する（既定値は置かない）。
`--post-datetime` / `--menu` を付ければそちらが優先される。
過去日時の枠は既存のシート行と GitHub フォルダを実データごと上書きするため、
`--allow-past` を明示しない限り停止する。

`--content-file` を付けない `python create_post.py` は Groq に文章を自動生成させる旧経路。
現在の運用では使わない（定時投稿の GitHub Actions は `post_scheduler.py` だけを実行する）。

5. 校閲（**省略不可**）。❌ が出たら content.json を直して 4 に戻る：

```bash
python review_post.py content.json
```

6. 後片付け（**省略不可**）。実行ログの `seed=XXXXXX` を渡す：

```bash
python cleanup_backgrounds.py --seed XXXXXX --force   # generate 画像があった回
python cleanup_backgrounds.py --no-generate --force   # reuse/edit だけの回（通常こちら）
```

`cleanup_backgrounds.py` は `backgrounds/` の画像と `generated/carousel_*.jpg` を削除し、
seed を `upload_history.json` に記録して Drive への重複アップを防ぐ。
seed が複数ある場合はスペース区切りで渡す。

**プレビューページの削除は自動**。`post_scheduler.py` が投稿成功時に
`docs/{slug}/index.html` を GitHub から削除する（失敗しても投稿フローは止まらない）。

## 修正依頼のフロー

修正は**チャット経由**、または**プレビューの「修正を頼む」**から受ける
（後者は GitHub Actions `revise.yml` で Claude Code が下と同じ手順で直し、LINE で知らせる。
仕組みは `apps_script/README.md`）。シート経由の自動修正（Groq）は 2026-07-11 に廃止済みで、復活させない。

1. チャットで修正指示を受けて content.json を直す。**スライドの文言を変えたら、
   キャプションの同じ内容の箇所も必ず一緒に直す**（指示が「スライド3」だけでも）
2. `python create_post.py --content-file content_YYYY-MM-DD-HHMM.json` を再実行
3. **修正指示文を渡して校閲する**（依頼内容が反映されたかも検証される）。
   前回校閲を通った版（`.git/content_baselines/`・全 worktree 共通）と比べ、
   スライドから消えた言い回しがキャプションに残っていると ❌ で止まる。
   キャプションに残すのが正しい語（一般的な語がたまたま一致した等）で止まった時だけ、
   `.git/content_baselines/<YYYY-MM-DD-HHMM>.json` を消すと比較がリセットされる：

```bash
python review_post.py content.json --revision "修正依頼の全文"
```

4. `cleanup_backgrounds.py` を実行する（新規投稿時と同じ）

校閲を通るたびに「どこを直したか」が `.git/content_history/` に自動で記録され、ダッシュボードの
振り返りに出る（同じ種類の修正が続いたら、作り方の標準に取り入れる）。表紙などを直して
`trial.where` の文言が消えたら `trial` も直す（校閲が止める）。

## リール動画は「手動投稿」

Graph API ではリールに本体の音源ライブラリ（トレンド音源）を付けられないため、
**リールだけは MIKIさんがアプリから音源を選んで投稿する**（2026-08-06〜）。
カルーセルの自動投稿フローは従来どおり。

```bash
python3 deliver_reel.py --datetime "2026/08/21 21:00" \
                        --video ~/Desktop/美喜のinstagram/miki-profile-reel/reel_new.mp4 \
                        --content-file content_2026-08-21-2100.json
```

ステータスは `確認待ち` →（配信）→ `手動投稿待ち` →（Graph APIで自動検知）→ `投稿済み`。
「手動投稿待ち」は自動投稿の対象外だが、`check_week_slots.py` からは枠が埋まって見えるので
重複してカルーセルが作られることはない。

詳細（配信手順・督促の仕組み・GitHub Pages を使う理由）→ `rules/reels.md`

## スプレッドシートの列（A〜H の8列固定）

| 列 | A | B | C | D | E | F | G | H |
|---|---|---|---|---|---|---|---|---|
| 内容 | 投稿日時 | メニュー種別 | 画像ファイル名 | 投稿文 | ハッシュタグ | 投稿メモ | ステータス | プレビューURL |

- **I列以降は使わない。** 2026-07-11 に修正指示・seed・alt_text を廃止した
- `alt_text` は content.json だけで管理する。seed は `create_post.py` のログから
  `cleanup_backgrounds.py --seed` に渡す。**どちらもシートに書かない**
- 書き込みは必ず `register_post.py` の `register()` / `update_spreadsheet_row()` を通す。
  範囲は `A:H` 固定（`SHEET_LAST_COL` / `SHEET_NUM_COLS`）で、行を更新するたびに
  I列以降を自動でクリアする。**この範囲を広げないこと**

## 過去の事故から得た教訓

詳細な記録は `rules/incidents.md`。要点だけ：

- **ルールを文章に書くだけでは、コードが古いと巻き戻る。** 恒久ルールは
  `review_post.py` の機械チェックか、コード側の恒久実装のどちらかに落とすこと
- **投稿を生成するディレクトリが origin/main から遅れていないか毎回確認する。**
  2026-08-08、ローカル main が4月版のまま4か月放置され「画像を作るコードは4月版・
  投稿するコードは8月版」という食い違いが起きた → `check_repo_sync.py`
- **同じルールを2か所に書かない。書いた瞬間から片方が腐り始める。**
  コード内の数値（px値・デフォルト値）をドキュメントに転記しないこと
