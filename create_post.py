import json
import os
import re
import unicodedata
from datetime import datetime

import requests
from groq import Groq

# HEIC画像（MIKIがDriveに追加する参考写真にiPhone由来のHEICが含まれる）を
# Pillowで開けるようにする。pillow-heif未導入の環境でも他形式は動くよう握りつぶす。
try:
    import pillow_heif
    pillow_heif.register_heif_opener()
except Exception:
    pass

from generate_carousel import (generate_with_slides, validate_photo_text,
                               VALID_CTA_LAYOUTS, OUTPUT_DIR as GENERATED_DIR)
from register_post import register
# Driveのテーマ名は review_post.py を正とする（同じ一覧を2か所に持たない）
from review_post import (VALID_REUSE_THEMES, EMPTY_REUSE_THEMES,
                         VALID_POST_STYLES, POST_STYLE_MAX_SLIDES,
                         NO_FOOTER_POST_STYLES, POST_STYLE_BODY_TYPES,
                         MOSAIC_TILE_COUNT, TEZUKURI_DESIGN_TYPES, check_trial)
from load_env import load_from_zshrc
load_from_zshrc()

# Meta Graph API のホスト。プロジェクト内の他スクリプト（instagram_api.py /
# get_recent_insights.py / fetch_posts_data.py / insight_report.py /
# fetch_and_upload_instagram.py / make_report_pptx.py）と同じ値にすること。
# ここだけ graph.instagram.com になっていたため、INSTAGRAM_ACCESS_TOKEN
# （Facebook発行のトークン）が解析できず、過去投稿の取得が常に失敗していた
# （"Invalid OAuth access token - Cannot parse access token"、2026-09-23 修正）。
# 値がずれていないかは check_repo_sync.py の check_graph_api_host() が見張る。
INSTAGRAM_API_BASE = "https://graph.facebook.com/v19.0"

SYSTEM_PROMPT = """あなたはエステティシャンMIKIのInstagram投稿コンテンツ担当です。
テーマを受け取り、カルーセル投稿のスライド内容・キャプション・ハッシュタグを生成してください。

## MIKIについて
- Instagram: @estmiki
- エステティシャン・リラクゼーションサロンオーナー
- 専門: ブライダルエステ・ご褒美エステ
- 名前の表記はMIKI（大文字）
- ※キャプション・スライドにサロン名は記載しない（MIKI個人への予約導線を優先する）

## ブランドメッセージ
- 土台となる肌・体・メンタルを整えることが全ての美しさの根幹
- 丁寧・温かみがある・押し付けがましくない文体
- CTAは「MIKI指名 Instagram限定20%OFF（VIPコースのみ）」「DMからご相談」
- 20%OFFはギフトチケット・ペアコースには使えない。キャプションのCTA行の次の行に「※ギフトチケット・ペアコースは対象外です」を書く

## ターゲット
- 20代後半〜40代の女性
- バリキャリ・正社員・平日休み（美容・ホテル・アパレル・飲食業界など）
- 美容好き・素直・ダイエットに成功したことがない

## 投稿スタイル（重要）
- キャプション構成（SEO対応・必ず守ること）：
  1. 1〜2行目：主要キーワードを含む導入文（Instagramの検索エンジン最適化のため。テーマに直接関連するキーワードを自然な文として含める）
  2. 3行目以降：「MIKIです。」から本文開始
- キャプション末尾に必ずCTAを入れる
- キャプションは必ずテーマに即した内容で書く（テンプレートをそのまま使わない）
- 文章の長さ：1000〜1500文字程度（段落は短く区切り、読みやすさを優先）
- 絵文字は3〜5個が適切（多すぎは幼稚な印象・少なすぎは固い印象。段落の締めとCTAのみ使用）
- **後述の「MIKIの実際の過去投稿」を必ず参照し、MIKIの文体・言い回し・テンポを捉えて書くこと**
- スタイル（自分語り・情報提供・共感訴求など）はテーマに応じてAIが判断する（固定ではない）

## カルーセルスライドのルール
- スライド数: 5〜6枚をコンテンツに応じてAIが最適な枚数を判断する
  （末尾2枚はシステムが自動追加するので含めない。合計7〜8枚が上限）
- filenameは "bg01.jpg" "bg02.jpg" ... と連番で指定する
- **スライドタイトル（title）にはMIKIを使っても良い（品格のある表現のみ）**
- **スライド本文（text/body フィールド）は一人称を「私」に統一する（MIKIを使わない）**
  - NG: 「MIKIは〜を大切にしています」→ OK: 「私は〜を大切にしています」
- スライドタイプと必須フィールド:

cover（表紙）:
  {"filename": "bg01.jpg", "type": "cover", "title": "タイトル（改行は\\nで）", "tag": "- サブタイトル -", "bg_strategy": "reuse|edit|generate", "reuse_index": 番号}

text（テキスト）:
  {"filename": "bg02.jpg", "type": "text", "title": "セクションタイトル", "text": "本文（改行は\\nで・一人称は「私」）", "bg_strategy": "reuse|edit|generate", "reuse_index": 番号}

list（リスト）:
  {"filename": "bg03.jpg", "type": "list", "title": "タイトル", "items": ["項目1（全角20文字以内）", "項目2", ...], "footer": "締めの一言（省略可）", "bg_strategy": "reuse|edit|generate", "reuse_index": 番号}

cta（コールトゥアクション）:
  {"filename": "bgN.jpg", "type": "cta", "title": "MIKI指名  Instagram限定20%OFF\n（VIPコースのみ）", "body": "本文（改行は\\nで）", "subtitle": <<CTA_SUBTITLE>>（固定文言・一字一句この通りに書く）, "bg_strategy": "reuse|edit|generate", "reuse_index": 番号}

## bg_strategyの判断基準
各スライドに bg_strategy を必ず指定してください。
- "reuse": 過去画像をそのまま背景として使用（雰囲気がほぼ合う場合）。reuse_indexで番号指定。
- "edit": 過去画像をベースにPIL加工して使用（雰囲気は合うが少し調整したい場合）。reuse_indexで番号指定。
  - textスライド: ブラー + 明度アップ（文字が読みやすいよう加工）
  - coverスライド: 彩度・コントラスト調整
  - listスライド: ブラー + 軽い暗化
  - ctaスライド: 半透明ホワイトオーバーレイ
- "generate": テーマに特化した新しい画像が必要な場合（表紙や印象的な場面に推奨）
過去投稿画像が利用可能な場合は、テーマに合うものを積極的に reuse/edit で活用してください。
reuse_indexは利用可能な過去画像リストの番号（0始まり）を指定。範囲外の番号は指定しないこと。
※ reuse/edit には reuse_source を必ず書くこと（"drive" / "instagram"）。
  "drive" の場合は reuse_theme（menu / bridal / lifestyle）と reuse_filename（Driveの実ファイル名）も
  必須で、reuse_index では代用できない（3点セットが欠けると投稿生成は例外で停止する）。

## ハッシュタグ候補
ブライダルエステ系: #ブライダルエステ #ブライダルエステ東京 #ブライダルエステ体験 #プレ花嫁2026 #大人花嫁 #東京花嫁 #六本木エステ
ご褒美エステ系: #ご褒美エステ #ご褒美時間 #自分へのご褒美 #大人の女性 #六本木エステ #リラクゼーション
アラサー・アラフォー系: #アラサー美容 #アラフォー美容 #大人の肌ケア #30代美容 #40代美容 #六本木エステ
サロン紹介系: #六本木エステ #エステ体験 #プライベートサロン

※「#AMRTA」「#AMRTA六本木」などサロン名タグは絶対に使用しないこと

## テキスト品質ルール（必ず守ること）

### 言語
- すべてのテキストは日本語で書くこと。英語・ローマ字・記号（「-」「・」以外）は一切使用しない

### スライド本文の文量・改行ルール
- textスライドの"text"フィールド:
  - 必ず5〜7行（\nで区切る）
  - 1行は自然な文節・文の区切りで改行（1行あたり15〜25文字程度）
  - 短すぎる行（5文字以下）や1語だけの行は絶対に作らない
  - 良い例: "車やスマホは定期メンテナンスが必要なように\n私たちの体も同じ。\n疲れを溜め込むと巡りが悪くなり\n肌荒れ・だるさ・免疫低下につながります。\n定期的にエステでリセットすることが\n体を長く健康に保つ一番の近道です。"

- listスライドの"items": 各項目15〜30文字の完結した文（箇条書きらしい短さ）

- ctaスライドの"body": 2〜4行、読者への具体的な呼びかけ。1行10〜30文字
  - **必ず「〜はMIKIにお任せください。」「〜をMIKIにお任せください。」で締めること（恒久ルール）**
  - 禁止フレーズ（絶対に使わない）: 「MIKIに会いに来てください」「MIKIに会いにきてください」「まずはお気軽にDMでご連絡ください」「お気軽にDMでご連絡ください」
  - subtitleはLP誘導の固定文言（変更禁止）なのでbodyに重複させない

### キャプションの書き方
- 段落の区切りは必ず\n\nを使うこと（段落間に空行を入れる）
- 各段落は3〜5文で構成し、完結した内容にする
- 1000〜1500文字程度、全体で7〜10段落程度

### 過去画像のreuse/edit選択
- caption_snippetを必ず確認してから戦略を選ぶこと
- snippet に「死海」「Bath Salt」「商品」「価格」「¥」「セール」が含まれる場合はgenerateを使う
- エステ施術・サロン・リラックス・女性の美容・スパに関連する内容の場合のみreuse/editを選ぶ

## 恒久デザインルール（修正依頼でも絶対に変えないこと）

### 背景画像のルール
- bg_promptには必ず小文字の "no people" を含めること（人物なし・静物・インテリア写真を優先）
- bg_promptにピンク系の色を指定しないこと（pink / magenta / fuchsia / blush / salmon は禁止）。
  white / beige / cream / gold / warm tone を使うこと
- 過激・性的・露骨な肌露出は避けること。ウェディングドレスや適度な露出は問題なし
- 不自然に過激な構図（施術中の肌露出など）は生成しない

### 末尾固定スライド
- 後ろから2枚目: slide8.jpg（固定メニュースライド）
- 最後: slide7.jpg（MIKIプロフィール）
- AIはこれらを slides に含めないこと（システムが自動追加する）

### 投稿全体のスライド上限
- AIが生成するスライドは最大6枚（slide8・slide7と合わせて合計8枚以内）

## 出力形式
必ずJSONのみを返してください。説明文は不要です。

{
  "slides": [...],
  "caption": "キャプション全文（1〜2行目にキーワード導入文、3行目から「MIKIです。」で開始、1000〜1500文字）",
  "hashtags": "#タグ1 #タグ2 ...",
  "alt_text": "画像の中に何が写っていて何が起きているかを短い文章で記載（キーワード羅列NG。例: 白いトリートメントベッドが並ぶ落ち着いた照明のエステルーム）",
  "memo": "このコンテンツの概要メモ＋MIKIへの予約が来やすくなるための提案（エンゲージメント・CTA改善案など）",
  "bg_prompt": "generate指定スライド用の背景画像生成プロンプト（英語、例: Japanese esthetic salon, warm beige, no people, luxury spa interior）"
}
"""

# CTAスライドの subtitle は review_post.py の固定文言が正。
# プロンプトに参照だけ書いても LLM は review_post.py を読めないので、
# 実際の文言を JSON 文字列として埋め込む（文言の正は1か所のまま）。
from review_post import CTA_REQUIRED_SUBTITLE as _CTA_SUBTITLE

SYSTEM_PROMPT = SYSTEM_PROMPT.replace(
    "<<CTA_SUBTITLE>>", json.dumps(_CTA_SUBTITLE, ensure_ascii=False)
)


BRIDAL_ADDON = """
## ブライダルエステ専用情報
- MIKIは自身も花嫁経験があり、それがブライダルエステを始めた原点
- 花嫁様の不安・迷いに寄り添う「一番の理解者」でありたいという姿勢
- これらはブライダルエステの投稿にのみ反映すること（一般エステには適用しない）
"""


def fetch_instagram_posts(limit: int = 30) -> list:
    """Meta Graph APIで過去の投稿を取得（キャプション・いいね数・画像URL含む）"""
    access_token = os.getenv("INSTAGRAM_ACCESS_TOKEN")
    account_id = os.getenv("INSTAGRAM_BUSINESS_ACCOUNT_ID")
    if not access_token or not account_id:
        print("  Instagram APIトークンまたはアカウントIDが未設定のためスキップ")
        return []

    url = f"{INSTAGRAM_API_BASE}/{account_id}/media"
    params = {
        "fields": "id,caption,like_count,media_type,media_url,timestamp",
        "limit": limit,
        "access_token": access_token,
    }
    try:
        res = requests.get(url, params=params, timeout=30)
        data = res.json()
        if "error" in data:
            print(f"  過去投稿取得失敗: {data['error'].get('message', data['error'])}")
            return []
        posts = data.get("data", [])
        posts.sort(key=lambda p: p.get("like_count", 0), reverse=True)
        print(f"  {len(posts)}件の過去投稿を取得")
        return posts
    except Exception as e:
        print(f"  過去投稿取得失敗: {e}")
        return []


def fetch_carousel_image_urls(post_id: str) -> list:
    """カルーセル投稿の子画像URLリストを取得"""
    access_token = os.getenv("INSTAGRAM_ACCESS_TOKEN")
    url = f"{INSTAGRAM_API_BASE}/{post_id}/children"
    params = {"fields": "media_url", "access_token": access_token}
    try:
        res = requests.get(url, params=params, timeout=30)
        children = res.json().get("data", [])
        return [c["media_url"] for c in children if "media_url" in c]
    except Exception:
        return []


_BAD_BG_KEYWORDS = [
    "死海", "Bath Salt", "bath salt", "期間限定価格", "セール", "値下げ",
    "オーダーメイドコース", "コース料金", "メニュー価格",
]


def collect_available_images(posts: list, menu_type: str = "") -> list:
    """過去投稿から画像URL一覧を作成（Groqへの参考情報として使用）
    明らかに不適切な背景（製品広告・価格キャンペーン）のみ除外する。
    """
    available = []

    for post in posts:
        media_type = post.get("media_type", "")
        caption = post.get("caption") or ""
        caption_snippet = caption[:60].replace("\n", " ")
        like_count = post.get("like_count", 0)

        # 製品広告・価格キャンペーン投稿は除外
        if any(kw in caption for kw in _BAD_BG_KEYWORDS):
            continue

        if media_type == "IMAGE":
            url = post.get("media_url")
            if url:
                available.append({
                    "url": url,
                    "like_count": like_count,
                    "caption_snippet": caption_snippet,
                })
        elif media_type == "CAROUSEL_ALBUM":
            urls = fetch_carousel_image_urls(post["id"])
            for u in urls:
                available.append({
                    "url": u,
                    "like_count": like_count,
                    "caption_snippet": caption_snippet,
                })
    return available


def list_reference_images() -> list:
    """「施術・メニュー紹介」フォルダから「参考N」画像を一覧取得する。
    ユーザーが随時追加した参考画像（参考1, 参考2, ...）を動的に検索する。
    Returns: [{"name": "参考1", "id": "..."}, ...]（名前の数値順でソート）
    """
    try:
        from drive_manager import list_drive_images
        all_files = list_drive_images("menu")
        refs = [f for f in all_files if f.get("name", "").startswith("参考")]
        # 数値部分でソート（参考1, 参考2, ... 参考10, ...）
        def _sort_key(f):
            name = f.get("name", "")
            num_part = name.replace("参考", "").split(".")[0]
            try:
                return int(num_part)
            except ValueError:
                return 999
        refs.sort(key=_sort_key)
        if refs:
            print(f"  参考画像: {len(refs)}枚 ({', '.join(f['name'] for f in refs)})")
        else:
            print("  参考画像: なし（Drive「施術・メニュー紹介」フォルダに「参考N」画像を追加してください）")
        return refs
    except Exception as e:
        print(f"  参考画像取得失敗: {e}")
        return []


def download_image(url: str, filename: str) -> bool:
    """指定URLから画像をbackgrounds/にダウンロード"""
    path = os.path.join("backgrounds", filename)
    try:
        res = requests.get(url, timeout=60)
        if res.status_code == 200 and len(res.content) > 10000:
            with open(path, "wb") as f:
                f.write(res.content)
            return True
    except Exception:
        pass
    return False


def edit_effect_type(slide: dict) -> str:
    """apply_edit_effect() に渡す「加工の種類」をスライドから決める。

    cta 型の加工は、写真の全面に白いもやを重ねる。これは案A
    （写真は上35%だけ・下はクリーム帯）で、写真をクリーム帯になじませるためのもの。
    案B版の CTA（layout: "photo"）は写真を全面に敷くので、同じ加工をすると
    直前まで続いた全面写真より白っぽくなり、最後の1枚だけ質感が変わる。
    案Bの型（frame / phrase）と同じく無加工で通す。
    """
    stype = slide.get("type", "text")
    # 手づくりデザインは、写真の明るさ・色をテンプレート（CSS）側で決める。
    # ここで案A用の加工（白いもや・彩度上げ）をかけると、試作で選ばれた見た目から離れる。
    if stype in POST_STYLE_BODY_TYPES["tezukuri"] or (
            stype == "cta" and slide.get("layout") in TEZUKURI_DESIGN_TYPES):
        return "none"
    if stype == "cta" and slide.get("layout") == "photo":
        # apply_edit_effect() はどの分岐にも当たらない種類を「加工なし」で通す。
        # frame を借りると、将来 frame 用の加工が足された時に CTA にも効いてしまう。
        return "none"
    return stype


IMAGE_ADJUSTMENTS_FILE = "image_adjustments.json"


def apply_image_adjustments(img, theme: str, filename: str):
    """image_adjustments.json に登録された「この写真は毎回こう補正する」を適用する。

    キーは "テーマ/ファイル名"（Drive 上の実ファイル名）。値は gamma（1未満で明るく）/
    brightness / contrast / color（いずれも 1.0 が無補正）。暗い写真を使うたびに
    content.json で補正を指定し直すと、回によって仕上がりが変わるため台帳に固定する。"""
    from PIL import ImageEnhance
    if not os.path.exists(IMAGE_ADJUSTMENTS_FILE):
        return img
    with open(IMAGE_ADJUSTMENTS_FILE, encoding="utf-8") as f:
        table = json.load(f)
    key = unicodedata.normalize("NFC", f"{theme}/{filename}")
    adj = next((v for k, v in table.items() if unicodedata.normalize("NFC", k) == key), None)
    if not adj:
        return img
    gamma = adj.get("gamma", 1.0)
    if gamma <= 0:
        raise ValueError(f"{IMAGE_ADJUSTMENTS_FILE} の {key}: gamma は0より大きい値にしてください（{gamma}）")
    if gamma != 1.0:
        lut = [round(255 * (p / 255) ** gamma) for p in range(256)]
        img = img.point(lut * len(img.getbands()))
    for name, enhancer in (("brightness", ImageEnhance.Brightness),
                           ("contrast", ImageEnhance.Contrast),
                           ("color", ImageEnhance.Color)):
        if adj.get(name, 1.0) != 1.0:
            img = enhancer(img).enhance(adj[name])
    print(f"    → 登録済みの写真補正を適用（{key}）")
    return img


def apply_edit_effect(img_path: str, slide_type: str, slide: dict = None) -> None:
    """PILで画像を加工してスライド種別に合った背景に仕上げる。

    【厳守・再発防止】ユーザーから「画像がぼやける／アスペクト比が変わる」と
    繰り返し指摘されている。以下を絶対に入れないこと:
      - ぼかし（ImageFilter.GaussianBlur）… 写真は鮮明に見せる
      - 1080x1350 への強制 resize … アスペクト比が崩れて被写体が伸びる
    アスペクト比はそのまま保持し、クロップは generate_carousel.py の
    crop_center_with_focus()（cover-fit センタークロップ）に任せる。

    slide を渡すと、Drive 画像なら image_adjustments.json の写真別補正を先に当て、
    `smoke_alpha`（白いスモークの濃さ 0〜255。cta の既定は80）をその回だけ上書きできる。"""
    from PIL import Image, ImageEnhance, ImageOps
    slide = slide or {}
    # iPhone の写真は「横向きで保存＋EXIFで回して見せる」ものがある
    # （例: IMG_8124.JPG は orientation=6）。convert("RGB") → JPEG保存 では
    # EXIF が落ちるため、先に回転を画素へ焼き込まないと横倒しのまま合成される。
    img = ImageOps.exif_transpose(Image.open(img_path)).convert("RGB")
    if slide.get("reuse_source") == "drive":
        img = apply_image_adjustments(img, slide.get("reuse_theme", ""), slide.get("reuse_filename", ""))

    if slide_type in ("text", "list"):
        img = ImageEnhance.Brightness(img).enhance(1.05)
    elif slide_type == "cover":
        img = ImageEnhance.Color(img).enhance(1.2)
        img = ImageEnhance.Contrast(img).enhance(1.1)

    smoke_alpha = slide.get("smoke_alpha", 80 if slide_type == "cta" else 0)
    if not 0 <= smoke_alpha <= 255:
        raise ValueError(f"smoke_alpha は0〜255で指定してください（{smoke_alpha}）")
    if smoke_alpha:
        overlay = Image.new("RGBA", img.size, (255, 255, 255, int(smoke_alpha)))
        img = img.convert("RGBA")
        img = Image.alpha_composite(img, overlay).convert("RGB")

    img.save(img_path, "JPEG", quality=90)


def generate_image_hf(bg_prompt: str, filename: str, seed: int = None) -> tuple:
    """HF FLUX.1-schnell で背景画像を生成して backgrounds/ に保存
    Returns: (成功したか, 使用したseed)
    """
    from hf_generator import generate_image
    path = os.path.join("backgrounds", filename)
    try:
        _, used_seed = generate_image(prompt=bg_prompt, seed=seed, output_path=path)
        return True, used_seed
    except Exception as e:
        print(f"    HF生成失敗: {e}")
        return False, seed or 0


# reuse / edit のスライドに必須のDrive指定。1つでも欠けたら投稿を作らない。
REQUIRED_DRIVE_REUSE_KEYS = ("reuse_source", "reuse_theme", "reuse_filename")
# reuse_source に書いてよい値。想定外の値は typo として止める。
VALID_REUSE_SOURCES = {"drive", "instagram"}
# bg_strategy に書いてよい値。typo（"reues" 等）はどの分岐にも入らず
# 末尾のHF生成に到達してしまうので、値そのものをここで確定させる。
VALID_BG_STRATEGIES = {"reuse", "edit", "generate", "local"}
# bg_prompt に書いてはいけない色（ピンク系）。white / beige / cream / gold / warm tone を使う。
# "rose"（white roses 等）は実績に正当な用例があるため入れていない。
BANNED_BG_PROMPT_WORDS = ("pink", "ピンク", "magenta", "fuchsia", "blush", "salmon")


def validate_bg_prompt(bg_prompt: str, where: str = "トップレベル") -> str:
    """bg_prompt が恒久ルール（ピンク禁止・no people 必須）を満たすか検証する。

    以前はここに既定値
    "Japanese esthetic salon, soft pink, elegant, luxury spa" を置いていたが、
    これ自体がピンク禁止違反かつ no people 抜けで、bg_prompt の書き忘れを
    ルール違反のまま静かに通してしまっていた。既定値は持たせず、
    content.json の記入漏れとして止める。
    """
    prompt = (bg_prompt or "").strip()
    if not prompt:
        raise ValueError(
            f"{where}の bg_prompt がありません。\n"
            f"  generate に落ちたスライドで使う共通プロンプトなので必ず書いてください。\n"
            f"  ピンク系は指定せず（white / beige / cream / gold / warm tone）、"
            f"\"no people\" を必ず含めること。\n"
            f"  例: Calm white powder room with round mirror vanity, soft natural light, "
            f"no people, high quality photo"
        )
    hit = next((w for w in BANNED_BG_PROMPT_WORDS if w in prompt.lower()), None)
    if hit:
        raise ValueError(
            f"{where}の bg_prompt にピンク系の色指定 '{hit}' が含まれています: {prompt}\n"
            f"  ピンクは禁止です。white / beige / cream / gold / warm tone を使ってください。"
        )
    # 大文字小文字は緩めない。review_post.py:180 が "no people" の完全一致で見ているため、
    # ここで "No People" を通すと create_post は通って校閲だけが ❌ になる食い違いが出る。
    if "no people" not in prompt:
        raise ValueError(
            f"{where}の bg_prompt に \"no people\" がありません: {prompt}\n"
            f"  人物なし（静物・インテリア写真）を指定してください。\n"
            f"  小文字の \"no people\" という文字列そのものを含めること"
            f"（review_post.py が完全一致で見るため \"No People\" は不可）。"
        )
    return prompt


def _may_fall_back_to_generate(slide: dict) -> bool:
    """このスライドが HF生成（generate）に行き着く可能性があるか。

    解決に失敗したら例外で止まる経路（＝生成へ落ちない）は False。
      - Drive の reuse / edit: ファイル名が見つからなければ ValueError
      - instagram の reuse / edit: 取得できなければ ValueError
      - local: local_path が無ければ ValueError（2026-09-21 に塞いだ）
    残るのは bg_strategy が "generate" の時と、省略された時だけ。

    ここが実態より広いと、一度も使われない bg_prompt の記入と no people 検査を
    強制することになり、原因の読めないエラーになる（案Bの flipbook は
    全スライドが local なので、まさにそうなっていた）。
    """
    return slide.get("bg_strategy") in (None, "", "generate")


def clear_stale_carousel_images() -> int:
    """generated/ に残った前回の carousel_*.jpg を、画像を作る前に消す。

    register_post.py の register() は generated/carousel_*.jpg を
    glob で「あるものを全部」拾う。従来は毎回必ず8枚だったので残骸は常に
    上書きされていたが、post_style で枚数が可変になると
      10枚の flipbook を作る → cleanup_backgrounds.py を回し忘れる
      → 次の8枚の standard に carousel_09 / carousel_10 が残る
      → standard 投稿が10ファイルでシート登録される
    という経路が開く。cleanup_backgrounds.py は人間が手で回す省略可能な
    ステップなので、ここで機械的に消しておく。
    """
    import glob
    stale = sorted(glob.glob(os.path.join(GENERATED_DIR, "carousel_*.jpg")))
    for path in stale:
        try:
            os.remove(path)
        except OSError as e:
            # 残骸が消えないまま進むと、register() の glob がそれを拾って
            # 別の投稿の画像が紛れ込む（この関数が防ぎたい事故そのもの）。
            # 呼び出しは背景を落とす前なので、ここで止めても何も巻き込まない。
            raise RuntimeError(
                f"generated/ の前回分を削除できません: {path}（{e}）\n"
                f"  手で消してから再実行してください。"
            ) from None
    if stale:
        print(f"  generated/ の前回分 {len(stale)}枚を削除しました")
    return len(stale)


def require_trial(content: dict) -> None:
    """trial（この投稿で試すこと）を、背景を1枚も落とす前に確かめる。

    review_post.py だけに置くと、create_post.py の後に回す校閲で初めて分かり、
    シート登録とプレビュー作成が済んだあとの作り直しになる（resolve_post_style と同じ理由）。
    """
    errors = [msg for ok, msg in check_trial(content) if not ok]
    if errors:
        raise ValueError("trial（この投稿で試すこと）に問題があります:\n  " + "\n  ".join(errors))


def resolve_post_style(content: dict) -> str:
    """content.json の post_style を確定し、枚数と末尾の構成をここで検査する。

    この検査を review_post.py だけに置いてはいけない。review_post.py は
    create_post.py の「後」に人間が手で回す（CLAUDE.md の新規投稿フロー）ため、
    回し忘れると枚数超過がどこにも引っかからず、register() がシートに登録し、
    投稿予定時刻になって初めて Graph API が弾く（post_scheduler.py の
    「エラー：」としてシートに残る）。
    rules/incidents.md「警告文は読み飛ばされるが ValueError は読み飛ばせない」。
    """
    style = content.get("post_style") or "standard"
    # 打ち間違い（"standerd" / "Standard" / "flipbok"）を素通りさせると、
    # NO_FOOTER_POST_STYLES に入らないので固定2枚は付くが、
    # 枚数上限が引けずに KeyError になる。値そのものをここで確定させる。
    if style not in VALID_POST_STYLES:
        raise ValueError(
            f"post_style=\"{style}\" は不正です"
            f"（{' / '.join(sorted(VALID_POST_STYLES))} のみ・小文字）。\n"
            f"  省略した場合は \"standard\" として扱われます。"
        )

    slides = content.get("slides") or []
    limit = POST_STYLE_MAX_SLIDES[style]
    if len(slides) > limit:
        footer_note = ("・末尾固定2枚を含まない" if style not in NO_FOOTER_POST_STYLES
                       else "・末尾固定2枚は付きません")
        raise ValueError(
            f"post_style=\"{style}\" のスライドが{len(slides)}枚あります"
            f"（上限{limit}枚{footer_note}）。\n"
            f"  Instagram の Graph API はカルーセル10枚までで、超えると"
            f"投稿予定時刻まで失敗が分かりません。"
        )

    # tile は mosaic 専用。他の post_style に混ざると、左上に区画1つだけの画面が
    # 影付きの文字で描かれる（影を許しているのは mosaic だけ）。
    if style != "mosaic":
        stray = [i + 1 for i, s0 in enumerate(slides) if s0.get("type") == "tile"]
        if stray:
            raise ValueError(
                f"type=\"tile\" は post_style=\"mosaic\" 専用です"
                f"（スライド{', '.join(map(str, stray))} / 現在: \"{style}\"）。"
            )

    # flipbook / phrase は末尾固定2枚を付けない。CTAスライドが最後に無いと、
    # review_post.py の CTA 固定文言チェックと check_lp_guidance() が
    # 見る対象を失い、予約導線が黙って消える。
    if style in NO_FOOTER_POST_STYLES:
        if not slides:
            raise ValueError(f"post_style=\"{style}\" なのに slides が空です。")
        last_type = slides[-1].get("type")
        if last_type != "cta":
            raise ValueError(
                f"post_style=\"{style}\" の最後のスライドは type=\"cta\" が必須です"
                f"（現在: \"{last_type}\"）。\n"
                f"  この形式は末尾固定2枚（slide8 / slide7）を付けないため、"
                f"CTAスライドが唯一の予約導線になります。"
            )

        # 手づくりデザインは1投稿1デザイン。型・CTA の layout・項目の中身を
        # 背景を落とす前にまとめて確かめる（tezukuri_render.validate_post）。
        if style == "tezukuri":
            from tezukuri_render import validate_post
            validate_post(slides)
        # 案Bの投稿は全面写真が続く。最後のCTAだけ案A（クリーム帯）になると
        # 質感が切り替わるので、layout: "photo" を必須にする。
        elif slides[-1].get("layout") != "photo":
            raise ValueError(
                f"post_style=\"{style}\" の最後のCTAには \"layout\": \"photo\" が必要です。\n"
                f"  付けないと最後の1枚だけクリーム帯になり、質感が切り替わります。"
            )

        # 宣言した post_style と中身が食い違っていないか。
        allowed = POST_STYLE_BODY_TYPES.get(style)
        if allowed:
            wrong = [(i + 1, s0.get("type"))
                     for i, s0 in enumerate(slides[:-1])
                     if s0.get("type") not in allowed]
            if wrong:
                detail = " / ".join(f"スライド{n}=\"{t}\"" for n, t in wrong)
                raise ValueError(
                    f"post_style=\"{style}\" に使えない型が混ざっています: {detail}\n"
                    f"  使えるのは {' / '.join(sorted(allowed))}（末尾のCTAを除く）。"
                )

        # mosaic は区画がちょうど埋まる枚数でないと、9枚目で写真も一文もそろわない。
        if style == "mosaic":
            n_tiles = sum(1 for s0 in slides if s0.get("type") == "tile")
            if n_tiles != MOSAIC_TILE_COUNT:
                raise ValueError(
                    f"post_style=\"mosaic\" の tile が{n_tiles}枚です"
                    f"（ちょうど{MOSAIC_TILE_COUNT}枚＋末尾のCTA）。"
                )

    for i, sl in enumerate(slides, 1):
        layout = sl.get("layout")
        if layout is None:
            continue
        # layout は cta だけが持つ。値の打ち間違い（"Photo" 等）は、黙って案Aに
        # 落ちて最後の1枚だけ質感が変わるので、ここで止める。
        if sl.get("type") != "cta":
            raise ValueError(f"スライド{i}: layout は cta 型だけに書けます（type=\"{sl.get('type')}\"）")
        if layout not in VALID_CTA_LAYOUTS:
            raise ValueError(f"スライド{i}: layout=\"{layout}\" は不正です"
                             f"（{' / '.join(sorted(VALID_CTA_LAYOUTS))}・省略で案A）")
        # 手づくりのデザイン名は post_style="tezukuri" の投稿でだけ使える。
        # ほかのスタイルで書くと、CTA だけが手づくりの描き方に切り替わってしまう。
        if layout in TEZUKURI_DESIGN_TYPES and style != "tezukuri":
            raise ValueError(f"スライド{i}: layout=\"{layout}\" は post_style=\"tezukuri\" の投稿でだけ使えます"
                             f"（今は post_style=\"{style}\"）")

    # 案Bの文字（phrase / note / 案B版CTA）が画像に収まるかを、背景を1枚も
    # 落とす前に確かめる。描画の時点で気づくと、Drive からのダウンロードや
    # generated/ の削除が済んだ後に止まることになる。
    for i, sl in enumerate(slides, 1):
        try:
            validate_photo_text(sl)
        except ValueError as e:
            raise ValueError(f"スライド{i}: {e}") from None

    return style


def _validate_reuse_fields(slides: list) -> None:
    """bg_strategy の値と reuse / edit スライドのDrive指定を、画像を1枚も落とす前に検査する。

    1つでも欠けると「静かに別の画像で投稿が完成する」経路に落ちるため、
    content.json の書き間違いとしてここで止める。
      - bg_strategy の typo → どの分岐にも入らず末尾のHF生成に到達
      - reuse_source 欠落 → "instagram" 扱い → 取得が空 → HF生成へ落ちて全スライドAI画像
      - reuse_theme 欠落  → かつては "reward"（Driveに0枚）扱い → 原因の読めないエラー
      - reuse_filename 欠落 → かつては Drive の reuse_index 番目（既定0番）を黙って採用
    """
    for i, slide in enumerate(slides):
        strategy = slide.get("bg_strategy")
        # 打ち間違い（"reues" 等）はどの分岐にも入らず末尾のHF生成に到達するので、
        # 「知らない値ならAI生成」にせず、書き間違いとしてここで止める。
        if strategy is not None and strategy not in VALID_BG_STRATEGIES:
            raise ValueError(
                f"スライド{i+1}: bg_strategy=\"{strategy}\" は不正です"
                f"（{' / '.join(sorted(VALID_BG_STRATEGIES))} のみ・小文字）。\n"
                f"  未知の値はどの分岐にも入らず、黙ってAI生成に落ちます。"
            )
        # local は解決時にファイルが無いと止まるが、それだと他スライドの
        # ダウンロードが済んだ後になる。reuse/edit と同じく事前に見る。
        if strategy == "local":
            local_path = slide.get("local_path", "")
            if not local_path:
                raise ValueError(
                    f"スライド{i+1}: bg_strategy=\"local\" なのに local_path がありません。"
                )
            if not os.path.exists(local_path):
                raise ValueError(
                    f"スライド{i+1}: local_path=\"{local_path}\" が見つかりません。"
                )
            continue
        if strategy not in ("reuse", "edit"):
            continue
        source = slide.get("reuse_source")
        # 値そのものが想定外（"Drive" / typo）だと3点セット検査を素通りして
        # Instagram経路 → HF生成へ落ちるので、値も含めてここで確定させる。
        if source and source not in VALID_REUSE_SOURCES:
            raise ValueError(
                f"スライド{i+1}: reuse_source=\"{source}\" は不正です"
                f"（{' / '.join(sorted(VALID_REUSE_SOURCES))} のみ・小文字）。\n"
                f"  Drive写真を使う場合は \"drive\" を指定してください。"
            )
        required = list(REQUIRED_DRIVE_REUSE_KEYS) if source in (None, "drive") else ["reuse_source"]
        missing = [k for k in required if not slide.get(k)]
        if missing:
            raise ValueError(
                f"スライド{i+1}: bg_strategy=\"{slide['bg_strategy']}\" なのに "
                f"{' / '.join(missing)} がありません。\n"
                f"  reuse_source / reuse_theme / reuse_filename は3点セットで必須です"
                f"（CLAUDE.md「content.json に必須の Drive 指定」）。\n"
                f"    reuse_source: \"drive\"\n"
                f"    reuse_theme:  {' / '.join(sorted(VALID_REUSE_THEMES))}\n"
                f"    reuse_filename: Driveの実ファイル名（大文字小文字・拡張子も一致必須）"
            )

        # テーマ名が不正だと Drive が空リストを返し、「ファイル名が見つかりません」という
        # 原因を取り違えさせるメッセージで止まる（テーマが悪いのにファイル名を疑わせる）。
        theme = slide.get("reuse_theme")
        if source in (None, "drive") and theme not in VALID_REUSE_THEMES:
            empty_note = ("（Drive に0枚のため使用不可）"
                          if theme in EMPTY_REUSE_THEMES else "")
            raise ValueError(
                f"スライド{i+1}: reuse_theme=\"{theme}\" は使えません{empty_note}。\n"
                f"  使えるのは {' / '.join(sorted(VALID_REUSE_THEMES))} のみです。"
            )


def stop_if_ng_photo(slides: list):
    """一覧ページの「素材」で使用NGにした写真を使っていたら止める。台帳を読めないときは知らせて続ける。"""
    import materials
    try:
        ng = materials.ng_photos()
    except Exception as e:
        print(f"⚠ 使用NGの写真を確認できませんでした（{type(e).__name__}）。確認せずに続けます")
        return
    hit = materials.ng_slides(slides, ng)
    if hit:
        raise ValueError("使用NGの写真が使われています。別の写真に替えてください: " + " / ".join(hit))


def resolve_backgrounds(slides: list, available_images: list, bg_prompt: str,
                        global_seed: int = None) -> int:
    """各スライドのbg_strategyに従って背景ファイルを決定しfilenameを更新
    Returns: 最後に使用したseed（generate時）
    """
    from PIL import Image as _Img, ImageOps as _ImgOps
    os.makedirs("backgrounds", exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d%H%M%S")
    last_seed = global_seed

    # 1枚もダウンロードする前に全スライドのDrive指定を検査する。ループの中で止めると
    # 「6枚目の記入漏れなのに1〜5枚目は既に backgrounds/ に落ちている」状態になる。
    _validate_reuse_fields(slides)

    print("\n背景画像を準備中...")
    for i, slide in enumerate(slides):
        strategy = slide.get("bg_strategy", "generate")
        # reuse/edit の reuse_source は _validate_reuse_fields() で存在と値を確定済み
        reuse_source = slide.get("reuse_source")
        reuse_index = slide.get("reuse_index", 0)
        filename = f"bg_{timestamp}_{i+1:02d}.jpg"
        path = os.path.join("backgrounds", filename)

        # --- Drive 画像を使用 ---
        if strategy in ("reuse", "edit") and reuse_source == "drive":
            from drive_manager import list_drive_images, download_drive_image
            theme = slide["reuse_theme"]
            drive_files = list_drive_images(theme)
            # reuse_filename は上で必須化済み。reuse_index による暗黙の代替採用はしない
            # （指定漏れを0番目の画像で黙って埋めていたのが従来の事故経路）。
            reuse_filename = slide["reuse_filename"]
            # 濁点などの内部の持ち方（NFC/NFD）が違うだけの名前は、同じ写真とみなす
            matched_file = next((f for f in drive_files if f["name"] == reuse_filename), None) or next(
                (f for f in drive_files if unicodedata.normalize("NFC", f["name"])
                 == unicodedata.normalize("NFC", reuse_filename)), None)
            if not matched_file:
                # 指定した写真が無いのに黙って別画像やAI生成へ落とすと、
                # 意図しない画像で投稿が出来上がってしまう。ここで止める。
                raise ValueError(
                    f"スライド{i+1}: Drive [{theme}] に '{reuse_filename}' が見つかりません。\n"
                    f"  ライブのDriveでファイル名を確認してください（大文字小文字・拡張子も一致必須）:\n"
                    f"    /usr/bin/python3 -c \"from drive_manager import list_drive_images; "
                    f"print([x['name'] for x in list_drive_images('{theme}')])\""
                )
            print(f"  スライド{i+1}: Drive画像を使用（{theme}/{matched_file['name']}）")
            if not download_drive_image(matched_file["id"], path):
                raise ValueError(
                    f"スライド{i+1}: Drive [{theme}] の '{reuse_filename}' のダウンロードに失敗しました。\n"
                    f"  AI生成へ自動フォールバックはしません。Drive側を確認してやり直してください。"
                )
            if strategy == "edit":
                apply_edit_effect(path, edit_effect_type(slide), slide)
            else:
                # reuse はそのまま転用（ぼかさない・鮮明に保つ）。
                # HEIC等を確実にJPEGへ正規化するため再保存のみ行う。
                # 写真別の補正（image_adjustments.json）は reuse でも毎回当てる。
                _bg = _ImgOps.exif_transpose(_Img.open(path)).convert("RGB")
                _bg = apply_image_adjustments(_bg, theme, reuse_filename)
                _bg.save(path, "JPEG", quality=90)
            slide["filename"] = filename
            continue

        # --- ローカルファイルを直接使用 ---
        elif strategy == "local":
            import shutil
            local_path = slide.get("local_path", "")
            if local_path and os.path.exists(local_path):
                shutil.copy(local_path, path)
                apply_edit_effect(path, edit_effect_type(slide), slide)
                slide["filename"] = filename
                print(f"  スライド{i+1}: ローカルファイルを使用（{local_path}）")
                continue
            # ここで黙ってHF生成に落ちると、指定したはずの写真とは別のAI画像で
            # 投稿が完成してしまう（rules/content-schema.md に「未対応の穴」として
            # 記録されていた挙動）。reuse/edit の解決失敗と同じく例外で止める。
            raise ValueError(
                f"スライド{i+1}: bg_strategy=\"local\" ですが "
                f"local_path=\"{local_path}\" が見つかりません。\n"
                f"  パスを確認してください。AI生成へのフォールバックはしません。"
            )

        # --- Instagram 過去投稿を使用 ---
        # ここで解決できなかった時に黙ってHF生成へ落とすと、2026-08-13 の
        # 「全スライドがAI画像」と同じ経路になる。Drive経路と同じく例外で止める。
        elif strategy in ("reuse", "edit"):
            if not available_images or reuse_index >= len(available_images):
                raise ValueError(
                    f"スライド{i+1}: reuse_source=\"instagram\" の過去画像 "
                    f"reuse_index={reuse_index} を解決できません"
                    f"（取得できた過去画像: {len(available_images)}枚）。\n"
                    f"  AI生成へ自動フォールバックはしません。"
                    f"reuse_source=\"drive\" でDrive写真を指定してください。"
                )
            img_info = available_images[reuse_index]
            print(f"  スライド{i+1}: 過去投稿を転用（いいね{img_info['like_count']}件）")
            if not download_image(img_info["url"], filename):
                raise ValueError(
                    f"スライド{i+1}: 過去投稿画像のダウンロードに失敗しました。\n"
                    f"  AI生成へ自動フォールバックはしません。"
                )
            if strategy == "edit":
                apply_edit_effect(path, edit_effect_type(slide), slide)
            else:
                # reuse はそのまま転用（ぼかさない・鮮明に保つ）。
                _bg = _ImgOps.exif_transpose(_Img.open(path)).convert("RGB")
                _bg.save(path, "JPEG", quality=90)
            slide["filename"] = filename
            continue

        # --- HF で新規生成（generate または上記失敗時） ---
        slide_seed = slide.get("seed") or global_seed
        # スライド個別のbg_promptがあればそちらを優先
        slide_prompt = slide.get("bg_prompt") or bg_prompt
        # 実際に生成へ渡す直前に、そのプロンプト自体もルール適合を確認する
        # （スライド個別 bg_prompt はここで初めて使われるため）。
        slide_prompt = validate_bg_prompt(slide_prompt, where=f"スライド{i+1}")
        print(f"  スライド{i+1}: HFで生成中...")
        success, used_seed = generate_image_hf(slide_prompt, filename, seed=slide_seed)
        if success:
            slide["filename"] = filename
            slide["_bg_generated"] = True  # Drive転用と区別する（Driveへの再アップロード判定用）
            last_seed = used_seed
            if not slide.get("seed"):
                slide["seed"] = used_seed
        else:
            fallback = f"slide{(i % 6) + 1}.jpg"
            slide["filename"] = fallback
            print(f"    → 生成失敗、フォールバック: {fallback}")

    return last_seed


def generate_content(theme: str, menu: str, notes: str = "",
                     past_posts: list = None, available_images: list = None,
                     reference_images: list = None) -> dict:
    client = Groq(api_key=os.getenv("GROQ_API_KEY"))

    system = SYSTEM_PROMPT
    if "ブライダル" in menu or "花嫁" in theme:
        system += BRIDAL_ADDON

    # 過去の高反応投稿キャプションを文体参考として追加
    if past_posts:
        top_captions = [
            p["caption"] for p in past_posts[:10]
            if p.get("caption") and len(p["caption"]) > 100
        ][:3]
        if top_captions:
            captions_text = "\n\n---\n\n".join(top_captions)
            system += f"""
## MIKIの実際の過去投稿（文体・言い回し・テンポの参考）
以下はMIKIの実際のInstagram投稿キャプションです。
言い回し・文体・特徴・テンポをよく読み、今回のテーマに合わせた内容を生成してください。
内容をそのまま使用したり、似た投稿を作ることはしないこと。

{captions_text}
"""

    # 参考画像（「施術・メニュー紹介」フォルダの「参考N」）の情報をGroqに渡す
    if reference_images:
        ref_list = "\n".join([
            f"- 参考{i+1}: ファイル名 \"{f['name']}\" (reuse_source=\"drive\", reuse_theme=\"menu\", reuse_filename=\"{f['name']}\")"
            for i, f in enumerate(reference_images)
        ])
        system += f"""
## 施術・メニュー紹介フォルダの参考画像（優先利用）
以下の画像がDriveの「施術・メニュー紹介」フォルダに入っています。
エステルーム・施術環境・メニューのテイストを参考にした画像です。
背景テイストのピンクが多い傾向があるため、これらのベージュ・ホワイト系の参考画像を優先的に活用してください。

{ref_list}

使用方法:
- reuse: bg_strategy="reuse", reuse_source="drive", reuse_theme="menu", reuse_filename="参考N" (そのまま転用)
- edit: bg_strategy="edit", reuse_source="drive", reuse_theme="menu", reuse_filename="参考N" (PIL加工転用)
- generate時の参考: bg_promptに「〜のような落ち着いたエステルーム空間」と記述して雰囲気を反映
"""
    else:
        system += "\n## 注意\n「施術・メニュー紹介」フォルダの参考画像は現在未登録です。bg_strategy=\"generate\"を使用してください。\n"

    # 利用可能な過去画像の一覧をGroqに渡す
    if available_images:
        img_list = "\n".join([
            f"- index {i}: いいね{img['like_count']}件, 内容「{img['caption_snippet']}」"
            for i, img in enumerate(available_images[:20])
        ])
        system += f"""
## 利用可能な過去投稿画像（bg_strategy指定用）
以下の画像が転用可能です。テーマ・雰囲気に合う場合は積極的に活用してください。
（キャプションの内容から画像の雰囲気を判断してください）

{img_list}

各スライドのbg_strategyを "reuse"（転用）"edit"（PIL加工転用）"generate"（新規生成）で指定し、
"reuse"/"edit"の場合はreuse_indexで上記の番号を指定してください。
"""
    else:
        system += "\n## 注意\n過去投稿画像は取得できませんでした。全スライドbg_strategy=\"generate\"にしてください。\n"

    user_message = f"テーマ: {theme}\nメニュー種別: {menu}"
    if notes:
        user_message += f"\n追加指示: {notes}"

    print("Groq APIでコンテンツを生成中...")
    response = client.chat.completions.create(
        model="llama-3.3-70b-versatile",
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user_message},
        ],
        max_tokens=4096,
    )

    raw = response.choices[0].message.content.strip()
    if raw.startswith("```"):
        raw = raw.split("```")[1]
        if raw.startswith("json"):
            raw = raw[4:]
    raw = _sanitize_json(raw)
    return json.loads(raw)


def _sanitize_json(raw: str) -> str:
    """JSON文字列内の不正な制御文字をエスケープ（簡易ステートマシン）"""
    import re
    # まず明らかに不要な制御文字を削除
    raw = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', raw)

    # JSON文字列内の生の改行・タブ・CRをエスケープ
    result = []
    in_string = False
    escape_next = False
    for ch in raw:
        if escape_next:
            result.append(ch)
            escape_next = False
        elif ch == '\\':
            result.append(ch)
            escape_next = True
        elif ch == '"':
            result.append(ch)
            in_string = not in_string
        elif in_string and ch == '\n':
            result.append('\\n')
        elif in_string and ch == '\r':
            result.append('\\r')
        elif in_string and ch == '\t':
            result.append('\\t')
        else:
            result.append(ch)
    return ''.join(result)


def _menu_to_theme(menu: str) -> str:
    """メニュー種別からDriveテーマを推定"""
    if "ブライダル" in menu or "花嫁" in menu:
        return "bridal"
    if "ご褒美" in menu or "自分磨き" in menu or "アラサー" in menu or "アラフォー" in menu:
        return "reward"
    if "施術" in menu or "メニュー" in menu or "コース" in menu:
        return "menu"
    return "lifestyle"


def _upload_backgrounds_to_drive(slides: list, theme: str) -> None:
    """resolve_backgrounds が **新規生成した** bg_*.jpg だけを
    Driveテーマフォルダにアップロードする（OAuth使用）。

    reuse / edit で Drive から落としてきた画像も backgrounds/bg_*.jpg という
    同じ名前になるため、ファイル名だけで判定するとサロンの実写がテーマフォルダに
    重複コピーされ、さらに AI生成画像もサロン写真と見分けがつかない状態で
    フォルダに混ざる。次の投稿がそれを reuse すると「意図しない生成画像の使用」に
    つながるので、resolve_backgrounds が付ける _bg_generated フラグで絞り込む。"""
    import json as _json
    from googleapiclient.discovery import build as _build
    from googleapiclient.http import MediaFileUpload as _MediaFileUpload
    from google.oauth2.credentials import Credentials as _OAuthCreds
    from google.auth.transport.requests import Request as _Request

    TOKEN_PATH = "token_drive.json"
    if not os.path.exists(TOKEN_PATH):
        print("  token_drive.json が見つかりません。Drive保存をスキップ")
        return

    folder_ids = {}
    if os.path.exists("drive_folders.json"):
        with open("drive_folders.json") as f:
            folder_ids = _json.load(f)
    folder_id = folder_ids.get(theme)
    if not folder_id:
        print(f"  Drive [{theme}] フォルダIDが未設定。Drive保存をスキップ")
        return

    try:
        creds = _OAuthCreds.from_authorized_user_file(TOKEN_PATH, ["https://www.googleapis.com/auth/drive"])
        if creds.expired and creds.refresh_token:
            creds.refresh(_Request())
        service = _build("drive", "v3", credentials=creds)
    except Exception as e:
        print(f"  Drive認証失敗（トークン期限切れの可能性）: {e}")
        print("  背景画像のDrive保存をスキップします")
        return

    print(f"\n生成した背景画像をDrive [{theme}] フォルダに保存中...")
    uploaded = 0
    for slide in slides:
        filename = slide.get("filename", "")
        if not filename.startswith("bg_") or not slide.get("_bg_generated"):
            continue
        local_path = os.path.join("backgrounds", filename)
        if not os.path.exists(local_path):
            continue
        try:
            metadata = {"name": filename, "parents": [folder_id]}
            media = _MediaFileUpload(local_path, mimetype="image/jpeg")
            service.files().create(body=metadata, media_body=media, fields="id").execute()
            print(f"  → {filename}")
            uploaded += 1
        except Exception as e:
            print(f"  → {filename} アップロード失敗: {e}")

    if uploaded:
        print(f"  Drive保存完了: {uploaded}枚")


def run(theme: str, menu: str, post_datetime: str, notes: str = "", content_file: str = None):
    # 過去のInstagram投稿を取得（コンテンツファイル指定時も背景画像選択に使用）
    print("過去のInstagram投稿を取得中...")
    past_posts = fetch_instagram_posts(limit=30)

    # 過去画像URLを一覧化（背景選択参考 + ダウンロード用）
    available_images = collect_available_images(past_posts) if past_posts else []
    if available_images:
        print(f"  利用可能な過去画像: {len(available_images)}枚")

    # 参考画像（「施術・メニュー紹介」フォルダの「参考N」）を取得
    print("参考画像を確認中...")
    reference_images = list_reference_images()

    if content_file:
        # Claude Codeが生成したコンテンツを読み込む（Groq呼び出しスキップ）
        print(f"コンテンツファイルを読み込みます: {content_file}")
        with open(content_file, "r", encoding="utf-8") as f:
            result = json.load(f)
    else:
        # Groqでコンテンツ生成（GitHub Actions等の自動化・旧来の動作）
        result = generate_content(theme, menu, notes, past_posts, available_images,
                                  reference_images=reference_images)

    # post_style と枚数・末尾構成を、背景を1枚も落とす前に確定させる
    post_style = resolve_post_style(result)
    if content_file:
        # 試すことが無い・今の内容と合わない content も、ここで止める（Groq の旧経路には無い項目）
        require_trial(result)
    # 前回の carousel_*.jpg を先に消す（失敗したら、何も落とさないうちに止まる）
    clear_stale_carousel_images()

    num_slides = len(result["slides"])
    print(f"\n生成完了！スライド数: {num_slides}枚（post_style={post_style}）")
    print(f"メモ: {result['memo']}")

    # 各スライドの背景をbg_strategyに従って解決
    # 共通 bg_prompt は generate に落ちうるスライドがある時だけ使われる。
    # 全スライドが Drive の reuse/edit（＝直近の実運用はほぼ全件これ）なら
    # 一度も参照されないので、その1フィールドで投稿作成を止めない。
    # 実際に使う時は resolve_backgrounds() が生成直前に validate_bg_prompt() へ通す。
    bg_prompt = result.get("bg_prompt")
    if any(_may_fall_back_to_generate(s) and not s.get("bg_prompt") for s in result["slides"]):
        bg_prompt = validate_bg_prompt(bg_prompt)
    global_seed = result.get("seed")
    stop_if_ng_photo(result["slides"])
    last_seed = resolve_backgrounds(result["slides"], available_images, bg_prompt,
                                    global_seed=global_seed)
    if last_seed:
        print(f"最終seed: {last_seed}（cleanup_backgrounds.py --seed 用）")

    # 新規生成した背景画像をDriveテーマフォルダに保存
    drive_theme = result.get("drive_theme") or _menu_to_theme(menu)
    _upload_backgrounds_to_drive(result["slides"], drive_theme)

    # slide8.jpg → slide7.jpg（MIKIプロフィール）を末尾2枚として自動追加。
    # 「standard のときだけ追加」ではなく「flipbook/phrase のときだけ抑止」と書く。
    # 未知の post_style が万一すり抜けても、既存挙動（固定2枚あり）に倒れる向き。
    if post_style in NO_FOOTER_POST_STYLES:
        print(f"\n最終スライド数: {len(result['slides'])}枚"
              f"（post_style={post_style} のため末尾固定2枚は付けません）")
    else:
        result["slides"].append({"filename": "slide8.jpg", "type": "raw"})
        result["slides"].append({"filename": "slide7.jpg", "type": "raw"})
        print(f"\n最終スライド数: {len(result['slides'])}枚（末尾2枚はslide8・slide7固定）")

    # 画像生成
    print("\nカルーセル画像を生成中...")
    generate_with_slides(result["slides"])

    # GitHubアップロード＆スプレッドシート登録
    print("\nスプレッドシートに登録中...")
    register(
        post_datetime=post_datetime,
        menu_type=menu,
        caption=result["caption"],
        hashtags=result["hashtags"],
        memo=result["memo"],
    )

    # content.jsonに _generated_dir を記録（同じcontent.jsonを別日時で再利用した際の混同防止）
    if content_file and os.path.exists(content_file):
        try:
            with open(content_file, "r", encoding="utf-8") as f:
                stored = json.load(f)
            dt = datetime.strptime(post_datetime, "%Y/%m/%d %H:%M")
            stored["_generated_dir"] = dt.strftime("%Y-%m-%d-%H%M")
            with open(content_file, "w", encoding="utf-8") as f:
                json.dump(stored, f, ensure_ascii=False, indent=2)
            print(f"content.json に _generated_dir={stored['_generated_dir']} を記録しました")
        except Exception as e:
            print(f"content.json の _generated_dir 記録スキップ: {e}")


# content_2026-08-10-2200.json のような日付入りファイル名から投稿日時を読む。
# 正規表現の正は content_baseline.py（review_post.py の前回版照合と共有）。
from content_baseline import CONTENT_FILENAME_DT_RE  # noqa: E402
POST_DATETIME_FMT = "%Y/%m/%d %H:%M"


class PostTargetUnresolved(ValueError):
    """投稿日時・メニュー種別が決められなかった。__main__ で parser.error に変換する。"""


def _str_field(meta: dict, key: str) -> str:
    """meta[key] が文字列のときだけ中身を返す。null や数値は「未指定」扱い。

    str(meta.get(key, "")) だと None が "None" になって truthy 判定を通り、
    後段のフォールバック（ファイル名など）に落ちなくなる。
    """
    raw = meta.get(key)
    return raw.strip() if isinstance(raw, str) else ""


def _load_content_meta(content_file: str) -> dict:
    """content.json をトップレベル情報の参照用に読む。読めなければ空dict。

    ここで落とさないのは、本読み込み（run() 内の json.load）に
    エラー報告を任せるため。ただし黙って素通りさせず理由は必ず出す。
    """
    if not content_file or not os.path.exists(content_file):
        return {}
    try:
        with open(content_file, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (ValueError, OSError) as e:
        # ValueError で JSONDecodeError と UnicodeDecodeError の両方を拾う。
        print(f"⚠️  {content_file} を読めませんでした（{type(e).__name__}: {e}）。"
              f"投稿日時・メニュー種別はファイル名と引数だけで判定します")
        return {}
    if not isinstance(data, dict):
        print(f"⚠️  {content_file} のトップレベルが dict ではありません（{type(data).__name__}）")
        return {}
    return data


def _dt_from_filename(content_file: str) -> str:
    """ファイル名 content_YYYY-MM-DD-HHMM.json → "YYYY/MM/DD HH:MM"。無ければ空文字。"""
    if not content_file:
        return ""
    m = CONTENT_FILENAME_DT_RE.fullmatch(os.path.basename(content_file))
    if not m:
        return ""
    y, mo, d, h, mi = m.groups()
    return f"{y}/{mo}/{d} {h}:{mi}"


def _dt_from_generated_dir(meta: dict) -> str:
    """_generated_dir("YYYY-MM-DD-HHMM") → "YYYY/MM/DD HH:MM"。無ければ空文字。"""
    raw = str(meta.get("_generated_dir", "")).strip()
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})-(\d{2})(\d{2})", raw)
    if not m:
        return ""
    y, mo, d, h, mi = m.groups()
    return f"{y}/{mo}/{d} {h}:{mi}"


def resolve_post_datetime(cli_value: str, content_file: str, meta: dict,
                          allow_past: bool = False) -> str:
    """投稿日時を決める。決められなければ PostTargetUnresolved を投げる。

    かつて --post-datetime に "2026/04/12 21:00" というハードコード既定値があり、
    省略すると黙って4月12日枠へ新規登録され、GitHub上の既存フォルダを実データごと
    上書きしていた（2026-04-18・2026-08-09 の2回発生）。**既定値は置かない。**

    優先順位（上ほど信頼できる）:
      1. --post-datetime
      2. content.json の post_datetime
      3. ファイル名 content_YYYY-MM-DD-HHMM.json

    `_generated_dir` は候補に**含めない**。あれは「意図した投稿日時」ではなく
    「前回どこへ生成したか」の記録で、上記の事故そのものによって汚染される
    （2026-08-09 の誤実行で実際に 2026-04-12-2100 へ書き換わった）。
    汚染された値が別の未来枠を指していると、警告も出せないまま
    その枠を上書きしてしまう。整合性チェック専用に留める。

    現在時刻との比較はナイーブな `datetime.now()`（＝実行環境のローカル時刻）で行う。
    このスクリプトは手元（JST）実行専用で、GitHub Actions からは呼ばれない。
    """
    from_file_name = _dt_from_filename(content_file)
    from_generated = _dt_from_generated_dir(meta)
    candidates = [
        (cli_value, "--post-datetime"),
        (_str_field(meta, "post_datetime"), f"{content_file} の post_datetime"),
        (from_file_name, "ファイル名"),
    ]
    resolved, source = next(((v, s) for v, s in candidates if v), ("", ""))

    if not resolved:
        raise PostTargetUnresolved(
            "投稿日時が決まりません。--post-datetime を指定してください。\n"
            '  例: --post-datetime "2026/08/10 22:00"\n'
            "  content.json に post_datetime を書くか、ファイル名を\n"
            "  content_YYYY-MM-DD-HHMM.json 形式にしても決まります。\n"
            "  （かつてここには 2026/04/12 21:00 という既定値があり、"
            "省略すると黙って過去枠を上書きしていました）"
        )

    try:
        dt = datetime.strptime(resolved, POST_DATETIME_FMT)
    except ValueError:
        raise PostTargetUnresolved(
            f"投稿日時の形式が不正です（{source} = {resolved!r}）。\n"
            '  "YYYY/MM/DD HH:MM" 形式で指定してください。例: "2026/08/10 22:00"'
        )

    # ゼロ埋めを正規化してから返す。strptime は "2026/8/10 22:00" も
    # "2026/08/10 22:0" も受理するが、register_post._slug_from_datetime() は
    # 単なる文字列置換、シートの突合も完全一致。正規化せずに渡すと
    # generated/2026-8-10-2200/ という別フォルダと重複行が黙って作られる
    # （このパッチが潰そうとしているのと同じクラスの事故）。
    normalized = dt.strftime(POST_DATETIME_FMT)
    print(f"投稿日時: {normalized}（{source} から決定）")
    if normalized != resolved:
        print(f"  （入力 {resolved!r} を正規化しました）")

    # 取り違えの早期発見。
    for other, label in ((from_file_name, "ファイル名"),
                         (from_generated, "_generated_dir")):
        if other and other != normalized:
            print(f"  ⚠️  {label} は {other} を指しています。取り違えていないか確認してください")

    # 過去枠への登録は既存の行・GitHubフォルダを実データごと上書きする。
    # 警告だけでは長いログに埋もれて見落とされる（2026-08-09 はそれで通ってしまった）ので、
    # 明示的なオプトインが無い限りここで止める。
    if dt < datetime.now() and not allow_past:
        raise PostTargetUnresolved(
            f"投稿日時 {normalized}（{source} から決定）は現在時刻より過去です。\n"
            "  過去枠に登録すると、その枠の既存シート行と GitHub の\n"
            f"  generated/{dt.strftime('%Y-%m-%d-%H%M')}/ を実データごと上書きします。\n"
            "  枠が正しければ --allow-past を付けて再実行してください。\n"
            "  未来の枠のつもりなら --post-datetime で明示してください。"
        )

    return normalized


def resolve_menu(cli_value: str, content_file: str, meta: dict) -> str:
    """メニュー種別（シートB列）を決める。決められなければ例外を投げる。

    --menu も "ご褒美エステ" のハードコード既定値を持っていたため、
    指定を忘れると実際と違う種別で登録されていた。既定値は置かない。
    """
    candidates = [
        (cli_value, "--menu"),
        (_str_field(meta, "menu"), f"{content_file} の menu"),
    ]
    resolved, source = next(((v, s) for v, s in candidates if v), ("", ""))
    if not resolved:
        raise PostTargetUnresolved(
            "メニュー種別が決まりません。--menu を指定してください。\n"
            '  例: --menu "ご褒美エステ"（他: ブライダルエステ / 美容情報 / '
            "はじめての方へ / 痩身エステ など）\n"
            "  content.json のトップレベルに menu を書いても決まります。"
        )
    print(f"メニュー種別: {resolved}（{source} から決定）")
    return resolved


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Instagram投稿コンテンツを生成・登録する")
    parser.add_argument("--content-file", help="Claude Codeが生成したcontent.jsonのパス（指定時はGroq生成をスキップ）")
    parser.add_argument("--theme", default="休みの日に一人でエステに行くことへの背中押し。疲れた体のリセット・リフレッシュ、首・肩・背中の凝りを解消し巡りを良くしてQOL向上", help="投稿テーマ（--content-file 未指定のGroq生成経路でのみ使用）")
    parser.add_argument("--menu", default="", help="メニュー種別（例: ご褒美エステ / ブライダルエステ / アラサー美容）。省略時は content.json の menu を見る")
    parser.add_argument("--post-datetime", default="", help='投稿日時（例: "2026/08/10 22:00"）。省略時は content.json の post_datetime → ファイル名 → _generated_dir の順に見る')
    parser.add_argument("--notes", default="", help="追加指示")
    parser.add_argument("--allow-past", action="store_true", help="過去日時の枠へ登録することを明示的に許可する（既存のシート行とGitHubフォルダを上書きします）")
    args = parser.parse_args()

    _meta = _load_content_meta(args.content_file)
    try:
        _post_datetime = resolve_post_datetime(
            args.post_datetime, args.content_file, _meta,
            allow_past=args.allow_past)
        _menu = resolve_menu(args.menu, args.content_file, _meta)
    except PostTargetUnresolved as e:
        parser.error(str(e))

    run(
        theme=args.theme,
        menu=_menu,
        post_datetime=_post_datetime,
        notes=args.notes,
        content_file=args.content_file,
    )
